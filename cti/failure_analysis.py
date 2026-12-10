"""Versioned native failure signatures and reviewed, future-only rule edits."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import sys

from .ingest import row
from .records import SHA256, StoreError, identity
from .store import Store, canonical, sha256

PREFIX = "failure-rule-v1:"
MAX_BATCH = 40


def signature(tag, phase, files):
    step = phase["steps"][-1]
    diagnostic = files.get(step["stderr"], b"").decode("utf-8", errors="replace")
    diagnostic = re.sub(r"/tmp/opencti/(?:input|output/work)/", "<workspace>/", diagnostic)
    diagnostic = re.sub(r"\b0x[0-9a-fA-F]{6,16}\b", "<address>", diagnostic)
    # A comparator writes its difference to a work artifact, not stderr.
    differences = []
    if tag == "DiffPgmOut":
        differences = [(name, sha256(data)) for name, data in sorted(files.items()) if name.endswith(".out.diff")]
    detail = {"version": 1, "tag": tag, "phase": phase["phase"], "signal": step["signal"],
              "exit_code": step["returncode"], "diagnostic": re.sub(r"\s+", " ", diagnostic).strip(),
              "differences": differences}
    return {"version": 1, "sha256": sha256(canonical(detail)), "phase": phase["phase"]}


def scope(test, image, fingerprint):
    return [test, image, fingerprint]


def rules(records):
    result = {}
    for item in records:
        if item["kind"] == "annotation" and item["key"][0].startswith(PREFIX):
            name = item["key"][0]
            if name not in result or item["version"] > result[name]["version"]:
                result[name] = item
    return result


def active_rules(records):
    return {tuple(item["data"]["scope"]): item["data"] for item in rules(records).values()
            if item["data"]["action"] == "mark"}


def match_rule(active, attempt, run):
    fingerprint = (attempt.get("failure_signature") or {}).get("sha256")
    rule = active.get(tuple(scope(attempt["test"], run.get("worker_image"), fingerprint)))
    starts = run.get("started_at")
    if rule and starts and datetime.fromisoformat(starts) > datetime.fromisoformat(rule["approved_at"]):
        return {"reviewer": rule["reviewer"], "reason": rule["reason"], "approved_at": rule["approved_at"]}
    return None


def preview(records, attempts, action):
    if (not isinstance(attempts, list) or not 1 <= len(attempts) <= MAX_BATCH or
            any(not isinstance(value, str) or not SHA256.fullmatch(value) for value in attempts) or
            len(set(attempts)) != len(attempts) or action not in ("mark", "withdraw")):
        raise ValueError("Choose one to forty distinct signed native failures and a rule action")
    eligible = {identity("attempt", item["key"]): item for item in records if item["kind"] == "attempt"}
    runs = {tuple(item["key"]): item["data"] for item in records if item["kind"] == "run"}
    existing = rules(records)
    changes = {}
    for attempt_id in sorted(attempts):
        attempt = eligible.get(attempt_id, {})
        data = attempt.get("data", {})
        fingerprint = (data.get("failure_signature") or {}).get("sha256")
        image = runs.get(tuple(attempt.get("key", ())[:2]), {}).get("worker_image")
        if data.get("status") != "failed" or not fingerprint or not image:
            raise ValueError("All selected attempts must have a verified native failure signature and image")
        dimensions = scope(attempt["key"][2], image, fingerprint)
        name = PREFIX + sha256(canonical(dimensions))
        previous = existing.get(name)
        if action == "withdraw" and (not previous or previous["data"]["action"] != "mark"):
            raise ValueError("A selected rule is already inactive")
        change = changes.setdefault(name, {"scope": dimensions, "revision": previous["version"] if previous else 0,
                                           "action": action, "sources": []})
        change["sources"].append(attempt_id)
    changes = [{"key": name, **change} for name, change in sorted(changes.items())]
    return {"review": sha256(canonical(changes)), "changes": changes}


def apply(store, attempts, action, review, reviewer, reason):
    if not reviewer.strip() or not reason.strip() or len(reviewer) > 120 or len(reason) > 1500:
        raise ValueError("Enter a reviewer and reason within the length limits")
    with (store.root / ".failure-rules.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        planned = preview(store.records(), attempts, action)
        if planned["review"] != review:
            raise ValueError("A selected rule changed. Preview the batch again.")
        when = datetime.now(timezone.utc).isoformat()
        edits = []
        for change in planned["changes"]:
            entry = row("annotation", [change["key"]],
                        {"scope": change["scope"], "action": action, "sources": change["sources"],
                         "approved_at": when, "reviewer": reviewer, "reason": reason})
            entry["version"] = change["revision"] + 1
            edits.append(entry)
        store.commit("failure-rule-review:" + review, edits)
        return {"review": review, "applied": len(edits)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preview", "apply"):
        action = commands.add_parser(name)
        action.add_argument("action", choices=("mark", "withdraw"))
        action.add_argument("attempts", nargs="+")
        if name == "apply":
            action.add_argument("--review", required=True)
            action.add_argument("--reviewer", required=True)
            action.add_argument("--reason", required=True)
    args = parser.parse_args()
    store = Store(args.state_dir)
    try:
        result = (preview(store.records(), args.attempts, args.action) if args.command == "preview"
                  else apply(store, args.attempts, args.action, args.review, args.reviewer, args.reason))
    except (ValueError, OSError, StoreError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
