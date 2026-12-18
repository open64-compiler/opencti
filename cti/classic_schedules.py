"""Read the Classic schedule matrix from operator-exported metadata and live logs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from pathlib import Path
from time import time
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from lib.cti_dashboard_metadata import week

from .api import APIError, Payload, Route
from .snapshots import read_regular

DAY = 86400
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun", "xxx")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
COLOR = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|[A-Za-z]{1,24}")
TOTALS = re.compile(r"^# TOTAL TESTS=(\d*),\s*PASS=(\d*),\s*FAIL=(\d*)")
START = re.compile(r"Start time was \w{3} (\w{3}\s+\d{1,2})")
VERSION = re.compile(r"^(?:# )?COMPILER_VERSION\s*--> (.*)")
TIMING = re.compile(r"TIME_TAKEN\s*-->\s*((\d+):(\d+):(\d+)\s+\[(\d+)\s+-\s+(\d+)\])")
OPTIONS = {"old_log", "actions", "show_setup", "show_version", "time_taken", "cellcolor"}
VISIBLE_COUNTS = {"passed", "failed", "running"}
DEFAULTS = {"actions": True, "show_version": False, "time_taken": False, "cellcolor": True}


def text(value, limit=4096):
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError("Invalid Classic schedule text")
    return value


def absolute(value):
    path = Path(text(value))
    if not path.is_absolute() or ".." in path.parts or path == Path(path.anchor):
        raise ValueError("Classic schedule files must use absolute paths")
    return str(path)


def load(path):
    return validate_schedule(json.loads(read_regular(path, 1024 * 1024)))


def validate_schedule(raw):
    if (not isinstance(raw, dict) or set(raw) != {"schema", "schedule", "title", "defaults", "menu", "rows"}
            or raw["schema"] not in ("opencti.classic-schedule/v1", "opencti.classic-schedule/v2")):
        raise ValueError("Expected an exported Classic schedule")
    absolute(raw["schedule"])
    text(raw["title"], 200)
    if (not isinstance(raw["defaults"], dict) or set(raw["defaults"]) != {"old_log", "show_setup"}
            or any(type(value) is not bool for value in raw["defaults"].values())):
        raise ValueError("Invalid Classic schedule defaults")
    if not isinstance(raw["menu"], dict):
        raise ValueError("Invalid Classic schedule menu")
    for label, url in raw["menu"].items():
        text(label, 200)
        text(url)
    if not isinstance(raw["rows"], list):
        raise ValueError("Expected an array of Classic schedule rows")
    for row in raw["rows"]:
        if (not isinstance(row, dict) or set(row) != {"options", "view", "tag", "actions", "color", "logs"}
                or not isinstance(row["logs"], dict) or set(row["logs"]) != set(DAYS)):
            raise ValueError("Invalid Classic schedule row")
        absolute(row["options"])
        for key in ("view", "tag", "actions", "color"):
            text(row[key])
        for path in row["logs"].values():
            absolute(path)
    return raw


@dataclass(frozen=True)
class Log:
    modified: float | None = None
    status: str = "setup"
    counts: tuple = (0, 0)
    version: str = ""
    stamp: str = ""
    timing: tuple | None = None
    passed: int = 0
    digest: str | None = None
    failures: dict[str, str] | None = None


def parse_log(content, modified, digest=None):
    status, counts, no_master, passed = "running", (0, 0), False, 0
    header, version, timing = True, "", None
    for line in content.splitlines():
        if found := TOTALS.match(line):
            total, passed, failed = (int(field or 0) for field in found.groups())
            counts = failed, total
            if not total:
                status = "setup"
            elif not failed and total == passed:
                status = "passed"
        elif line.startswith("# End Time was ") and status == "running":
            status = "passed" if no_master else "failed"
        elif line.startswith("# Total Number of"):
            no_master = "No Master" in line
        if re.match(r"^# At .+? there ", line):
            status = "running"

        if header:
            if line.startswith(("# END OF HEADER", "# http://", "http://")):
                header = False
            elif found := VERSION.match(line):
                version = found[1].rstrip()
        elif found := TIMING.search(line):
            hours, minutes, seconds, end, start = map(int, found.groups()[1:])
            timing = (hours * 3600 + minutes * 60 + seconds, start, end, ":".join(found.groups()[1:4]))
    match = START.search(content.partition("\n")[0])
    failures = summary_failures(content) if digest else None
    return Log(modified, status, counts, version, match[1] if match else "", timing, passed, digest, failures)


def iter_summary_failures(lines, *, include_passes=False):
    """Read counted summary sections, skipping passes for the failure matrix."""
    kind, remaining = "", 0
    for line in lines:
        if section := re.match(r"# Total Number of (.+) =\s*(\d+)", line):
            kind, count = section.groups()
            remaining = 0 if not include_passes and kind.lower() == "passes" else int(count)
        elif remaining and line.strip() and not line.lstrip().startswith("#"):
            yield line, kind
            remaining -= 1


def summary_failures(content):
    return dict(iter_summary_failures(content.splitlines()))


def read_log(name, *, identify=False):
    path = Path(name)
    try:
        modified = path.stat().st_mtime
    except (OSError, ValueError):
        return Log()
    try:
        raw = read_regular(path)
        return parse_log(raw.decode("utf-8", errors="replace"), modified, sha256(raw).hexdigest() if identify else None)
    except (OSError, ValueError):
        return Log(modified, "unavailable")


def read_options(query, defaults):
    try:
        fields = parse_qs(query, max_num_fields=len(OPTIONS), keep_blank_values=True, strict_parsing=True) if query else {}
        if fields.keys() - OPTIONS or any(values not in (["0"], ["1"]) for values in fields.values()):
            raise ValueError
    except ValueError as exc:
        raise APIError(400, "invalid_schedule_options", "Use 0 or 1 for a supported schedule option.") from exc
    return {**DEFAULTS, **defaults, **{key: values[0] == "1" for key, values in fields.items()}}


def format_time(seconds):
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def snapshot(name, schedule, options, classic_url, *, now=None, files=None):
    if schedule["schema"] == "opencti.classic-schedule/v2":
        classic_url = None
    epoch = int(time()) if now is None else now
    headers = week(epoch)["headers"]
    days = [header[:3].lower() for header in headers]
    today = days[0]
    logs = {}

    def log(path):
        if path not in logs:
            logs[path] = read_log(path)
        return logs[path]

    def link(page, **params):
        if classic_url:
            return f"{classic_url.rstrip('/')}/cgi-bin/{page}.cgi?{urlencode(params)}"
        return None

    def artifact(role, path=""):
        return files(name, role, path) if files else None

    columns = []
    today_version = ""
    for index, (header, day) in enumerate(zip(headers, days)):
        version = ""
        if options["show_version"] and (day != today or index == 0 or not today_version):
            window = (DAY if index == 0 else 7 * DAY) if day == today else 0
            for row in schedule["rows"]:
                observed = log(row["logs"][day])
                if observed.modified is not None and (not window or window - DAY < epoch - observed.modified < window):
                    if observed.version:
                        version = observed.version
                        break
        if index == 0:
            today_version = version
        columns.append({"label": header[:3] if options["old_log"] else header, "version": version})

    rows, totals = [], [{"failed": 0, "total": 0, "seconds": 0, "start": None, "end": None} for _ in days]
    for index, row in enumerate(schedule["rows"]):
        cells, tmout, first_today = [], None, True
        for column, day in enumerate(days):
            path = row["logs"][day]
            observed = log(path)
            if day == today:
                if observed.modified is not None and epoch - observed.modified < DAY:
                    # A current run owns this weekday. Do not count last week's slot again.
                    days[-1] = "xxx"
                elif first_today:
                    cells.append(None)
                    first_today = False
                    continue
            if tmout is None:
                tmout = artifact("tmout", path + ".tmout") or link("get-file", file=path + ".tmout", view=row["view"])
            status = observed.status
            if (not options["old_log"] and observed.modified is not None
                    and abs(observed.modified - (epoch - (column + 1) * DAY)) > 4 * DAY):
                status = "outdated"
            if observed.timing:
                seconds, start, end, _ = observed.timing
                total = totals[column]
                total["seconds"] += seconds
                if start:
                    total["start"] = start if total["start"] is None else min(start, total["start"])
                if end:
                    total["end"] = end if total["end"] is None else max(end, total["end"])
            if status in VISIBLE_COUNTS:
                totals[column]["failed"] += observed.counts[0]
                totals[column]["total"] += observed.counts[1]
            cells.append(None if status == "setup" and not options["show_setup"] else {
                "day": day.capitalize(), "status": status, "href": artifact("log", path) or link("get-log-file", log=path),
                "counts": observed.counts if status in VISIBLE_COUNTS else None,
                "stamp": observed.stamp if options["old_log"] else "",
                "duration": observed.timing[3] if observed.timing and status in VISIBLE_COUNTS else "",
            })
        params = {"file": row["options"]}
        if "/" not in row["tag"]:
            params["view"] = row["tag"]
        rows.append({"options": Path(row["options"]).name, "tag": row["tag"], "option_href": artifact("options", row["options"]) or link("get-options-file", **params),
                     "tmout": tmout, "actions": row["actions"], "cells": cells, "color_class": f"classic-{name}-{index}"})
    aggregate = [{"failed": item["failed"], "total": item["total"],
                  "percent": f'{100 * item["failed"] / item["total"]:.2f}' if item["total"] else "",
                  "cumulative": format_time(item["seconds"]),
                  "elapsed": format_time(max(0, item["end"] - item["start"])) if item["start"] and item["end"] else "00:00:00"}
                 for item in totals]
    legacy_page = classic_url.rstrip("/") + "/cgi-bin/show-schedule.cgi" if classic_url else None
    menus = []
    for label, target in sorted(schedule["menu"].items()):
        try:
            url = urljoin(legacy_page or "", target)
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme in {"http", "https"} and parts.netloc and not parts.username and not parts.password:
            menus.append({"label": label, "href": url})
    params = {"sched": schedule["schedule"]}
    if options["old_log"]:
        params["old_log"] = "1"
    links = {"failures": link("show-failures", **params), "schedule": artifact("schedule") or link("get-file", file=schedule["schedule"]),
             "start": link("start_tests", sched=schedule["schedule"])}
    if classic_url:
        links["scheduler"] = classic_url.rstrip("/") + "/dtm/www/cgi-bin/dTMState.php"
    return {"title": schedule["title"], "as_of": datetime.fromtimestamp(epoch).astimezone().isoformat(),
            "columns": columns, "rows": rows, "totals": aggregate, "options": options, "links": links, "menu": menus}


class ClassicSchedules:
    def __init__(self, registrations, checkout, classic_url):
        self.schedules = {}
        self.classic_url = classic_url
        for registration in registrations:
            name, separator, path = registration.partition("=")
            if not separator or not NAME.fullmatch(name) or name in self.schedules or not path:
                raise ValueError("Use --classic-schedule NAME=/absolute/path/to/export.json with a unique name")
            path = Path(absolute(path)).resolve(strict=True)
            if checkout in path.parents:
                raise ValueError("Keep exported Classic schedules outside the source checkout")
            self.schedules[name] = load(path)

    def colors(self):
        rules = []
        for name, schedule in self.schedules.items():
            for index, row in enumerate(schedule["rows"]):
                if COLOR.fullmatch(row["color"]):
                    rules.append(f".schedule-table tr.classic-{name}-{index} > * {{ background: {row['color']}; }}")
        return "\n".join(rules)

    def resolve(self, path, query, failure_views=(), files=None, start=None):
        if path == "/v1/classic-schedules":
            return Route(read=lambda: {"schedules": [{"id": name, "title": record["title"]}
                                                     for name, record in self.schedules.items()]})
        if path == "/classic-schedule-colors.css":
            return Route(read=lambda: Payload(self.colors().encode(), "text/css"))
        match = re.fullmatch(r"/v1/classic-schedules/([a-zA-Z0-9_-]{1,64})", path)
        if match and match[1] in self.schedules:
            name = match[1]
            schedule = self.schedules[name]
            options = read_options(query, schedule["defaults"])
            def read():
                view = snapshot(name, schedule, options, self.classic_url, files=files.href if files else None)
                view["triage_logs"] = files.triage_links(name) if files else []
                view["extra_files"] = files.extra_links(name) if files else []
                view["builds"] = files.build_links(name) if files else []
                if name in failure_views:
                    view["links"]["failures"] = "/classic-failures?" + urlencode({
                        "schedule": name, "old_log": int(options["old_log"]),
                    })
                if start and (launch := start(name)):
                    view["links"]["start"] = launch
                return view

            return Route(read=read)
        return None
