"""Preview and dispatch named local schedules from pinned native OpenCTI plans."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .adapters import native_dsl
from .adoption import private_json
from .catalog import identity
from .native_catalog import CAMPAIGN, NATIVE_OPTIONS, prepare, retained_plan
from .native_harness import execute
from .records import SHA256
from .store import Store

SCHEMA = "opencti.native-schedules/v1"
NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
HOUR_MINUTE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def load_config(path):
    config = private_json(path, 32 * 1024)
    if (not isinstance(config, dict) or set(config) != {"schema", "timezone", "schedules"}
            or config["schema"] != SCHEMA or not isinstance(config["timezone"], str)
            or not isinstance(config["schedules"], list) or len(config["schedules"]) > 32):
        raise ValueError("Expected a private native schedule configuration")
    names = set()
    for rule in config["schedules"]:
        if not isinstance(rule, dict) or set(rule) != {"name", "plan", "weekdays", "at"}:
            raise ValueError("Each schedule requires name, plan, weekdays and at")
        name, plan, days, at = (rule[key] for key in ("name", "plan", "weekdays", "at"))
        if (not isinstance(name, str) or not NAME.fullmatch(name) or name in names
                or not isinstance(plan, str) or not SHA256.fullmatch(plan)
                or not isinstance(at, str) or not HOUR_MINUTE.fullmatch(at)
                or not isinstance(days, list) or not days or any(day not in WEEKDAYS for day in days)
                or len(days) != len(set(days))):
            raise ValueError(f"Invalid or duplicate schedule {name!r}")
        names.add(name)
    return ZoneInfo(config["timezone"]), config["schedules"]


def preview(store, rules, now, names=()):
    if set(names) - {rule["name"] for rule in rules}:
        raise ValueError("Select only names from the schedule configuration")
    records = store.records()
    rows = []
    for rule in rules:
        name = rule["name"]
        if names and name not in names:
            continue
        plan = retained_plan(store, rule["plan"])
        if plan.get("options_reader") != NATIVE_OPTIONS and plan["schema"] != native_dsl.PLAN:
            raise ValueError(f"Schedule {name} requires a Python-only native run plan")
        campaign = native_dsl.CAMPAIGN if plan["schema"] == native_dsl.PLAN else CAMPAIGN
        run_key = f"schedule-{name}-{now.date().isoformat()}"
        key = [campaign, run_key]
        current = next((row for row in reversed(records) if row["kind"] == "run" and row["key"][1] == run_key
                        and row["key"][0] in (CAMPAIGN, native_dsl.CAMPAIGN)), None)
        if current and current["data"]["native_plan_id"] != rule["plan"]:
            raise ValueError(f"Schedule {name} already has a run for this date with a different plan")
        status = current["data"]["state"] if current else None
        due = WEEKDAYS[now.weekday()] in rule["weekdays"] and now.strftime("%H:%M") >= rule["at"]
        identifier = identity("run", key)
        rows.append({"name": name, "time": rule["at"], "weekdays": rule["weekdays"], "plan": plan["id"],
                     "tests": [test["id"] for test in plan["tests"]], "due": due, "state": status,
                     "totals": current["data"].get("totals") if current else None,
                     "run_key": run_key, "run_id": identifier, "dashboard_path": f"/?run={identifier}" if current else None})
    return rows


def run_due(store, rules, now, names=()):
    with (store.root / ".schedule.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("A scheduler is already running for this store") from exc
        rows = preview(store, rules, now, names)
        for row in rows:
            if not row["due"] or row["state"] not in (None, "planned", "running"):
                continue
            if row["state"] is None:
                prepare(store, row["plan"], row["run_key"])
            result = execute(store, row["run_key"])
            row.update(state=result["state"], totals=result["totals"], dashboard_path=f'/?run={row["run_id"]}')
        return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--name", action="append", default=[], help="select a configured schedule, repeatable")
    parser.add_argument("action", choices=("preview", "run-due"))
    args = parser.parse_args(argv)
    try:
        zone, rules = load_config(args.config)
        now = datetime.now(timezone.utc).astimezone(zone)
        action = preview if args.action == "preview" else run_due
        rows = action(Store(args.state_dir), rules, now, args.name)
    except (OSError, ValueError, ZoneInfoNotFoundError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps({"checked_at": now.isoformat(), "timezone": zone.key, "schedules": rows}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
