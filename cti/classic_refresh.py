"""Refresh a registered Classic JSON failure snapshot from live summary logs."""

import argparse
from contextlib import nullcontext
import fcntl
import json
from hashlib import sha256
import os
from pathlib import Path
import re
from time import time

from lib.cti_artifacts import MAX_BYTES, read_artifact_bytes, artifact_lines
from lib.cti_dashboard_metadata import failure_codes, week
from .api import APIError, Route, unique_keys
from .classic_annotations import known_failure, records
from .classic_details import child_parts, log_header
from .classic_failures import load_snapshot, read_snapshot, validate_snapshot, valid_digest
from .classic_files import encode, roots
from .classic_schedules import (DAY, DAYS, TOTALS, absolute, load, summary_failures, summary_rows,
                                text as checked_text, validate_schedule)
from .snapshots import read_regular
from .store import atomic_write

SOURCE_SUFFIX = re.compile(r"\.(?:[cCif](?:90)?|list|cc|cpp)$")
DIFFS = {
    "COMPILER or LINKER DIFFERENCE FAILURES": "err.diff",
    "OUTPUT DIFFERENCE FAILURES": "out.diff",
    "GDB OUTPUT DIFFERENCE FAILURES": "out.diff",
    "CYCLE COUNT DECREASE FAILURES": "cycdiff",
    "CYCLE COUNT INCREASE FAILURES": "cycdiff",
}
CYCLE_ROW = re.compile(r"^#\s+(?:\S+\s+)?\d+\s+\d+\s+")
DIAGNOSTIC = re.compile(
    r"\*\*\* TCG assertion \d+|\*\*\* ASSERT \*\*\* Failed|core *dump|[Ee]rror\s+#\d+|"
    r": error\s+\d+:|ERROR\s+\d+|[Ii]nternal (?:failure|error)|Internal Compiler Error|"
    r"panic\s+\d+|Assertion failed:|ASM_BACKEND fatal error:|^f90: error \d+:|"
    r"^\( *2\) +0x[0-9a-f]+ +.*\[.*\]|syntax error|Stale NFS file|Unable to find library|"
    r" not found\.| Permission denied|^touch: .* cannot create|ignoring system call|"
    r"malloc: Could not allocate|: No such file or directory|catastrophic error:|"
    r"Execute permission denied|aCC runtime: |The program died with SIG(?:SEGV|ILL)|"
    r": error[:(]|: catastrophic error\(|This application has requested the Runtime to terminate|"
    r"Open file error:|INTERNAL ERROR:|ld returned \d+ exit status|Error:|Unexpected signal|"
    r": cannot execute binary file|Assertion failure|Compiler Error in|FATAL ERROR|Error from dlsym|"
    r"ERROR \*\*\*\*|Not found by dlsym|Not supported on linux|Unexpected relocation table entry|"
    r"not implemented|could not be opened:|INTRINSICs are not supported|The program returned"
)


def directory_files(path, allowed):
    try:
        # Only list local directories under configured roots without following
        # a child symlink. Individual reads also verify each path component.
        boundary = next((root for root in allowed if path == root or root in path.parents), None)
        if boundary is None:
            return []
        if path.resolve(strict=True) != boundary.resolve(strict=True) / path.relative_to(boundary):
            return []
        return sorted(path.iterdir())
    except (OSError, RuntimeError):
        return []


def diagnostic_lines(lines, suffix):
    if suffix == "cycdiff":
        return next((line for line in lines if CYCLE_ROW.search(line)), "")
    iterator = iter(lines)
    if suffix:
        next(iterator, None)
        return next(iterator, "")
    for line in iterator:
        if line.startswith("# Did we get a coredump?"):
            continue
        if line.startswith("diff failed -----------"):
            return next(iterator, "").rstrip("\r\n")
        if "(Warning)" not in line and re.search(r"^ld: |Unsatisfied .*symbol", line):
            return line.rstrip("\r\n")
        if DIAGNOSTIC.search(line):
            return line.rstrip("\r\n")
    return ""


def bounded_lines(stream):
    """Read large logs without treating fragments of an oversized line as new messages."""
    limit = 64 * 1024
    while line := stream.readline(limit + 1):
        if len(line) <= limit:
            yield line
            continue
        while line and not line.endswith(("\n", "\r")):
            line = stream.readline(limit)
        yield ""  # Preserve line numbering in two-line diff reports.


def diagnostic(work, test, result, allowed, *, encoding="utf-8", stream=False):
    try:
        parts = child_parts(test)
    except ValueError:
        return ""
    directory = work.joinpath(*parts[:-1])
    stem, stripped = SOURCE_SUFFIX.subn("", parts[-1])
    if not stripped:
        directory /= stem
    suffix = DIFFS.get(result, "")
    for path in directory_files(directory, allowed):
        name = path.name
        if suffix:
            eligible = name.startswith(stem + ".") and name.endswith(suffix)
        else:
            eligible = name == "compare.results" or (
                name.startswith(stem + ".") and name.lower().endswith(("err", "err.pbo", "diff", "out", "log")))
        if not eligible:
            continue
        try:
            if stream:
                with artifact_lines(path, allowed, encoding, workspace=work) as lines:
                    message = diagnostic_lines(bounded_lines(lines), suffix)
            else:
                raw, _ = read_artifact_bytes(path, allowed)
                message = diagnostic_lines(raw.decode(encoding, errors="replace").splitlines(keepends=True), suffix)
        except (OSError, OverflowError):
            continue
        if message:
            return message
    return ""


def checked_summary(text):
    """Check each counted section before replacing a usable weekday snapshot."""
    totals, passed, failures, passes_listed = None, 0, {}, False
    try:
        for line, kind in summary_rows(text.splitlines(), require_complete=True):
            if line.startswith("# TOTAL TESTS"):
                counts = re.fullmatch(r"# TOTAL TESTS=(\d+),\s*PASS=(\d+),\s*FAIL=(\d+)(?:,\s*RUNNING=(\d+))?\s*", line)
                if not counts or totals is not None:
                    raise ValueError("Invalid summary counts")
                totals = tuple(int(value) if value is not None else None for value in counts.groups())
            elif line.lower().startswith("# total number of passes ="):
                passes_listed = True
            elif kind:
                if kind.lower() == "passes":
                    passed += 1
                elif line in failures:
                    raise ValueError("Duplicate failure")
                else:
                    failures[line] = kind
        if totals is None:
            if not failures and not passed:
                raise ValueError("Empty running summary")
            return [2, 0, 0, 0], failures
        total, successes, failed, running = totals
        # CTI_REPORT_PASSES permits complete logs without a PASSES section.
        if (failed != len(failures) or (passes_listed and successes != passed)
                or successes + failed > total
                or (running is not None and total != successes + failed + running)):
            raise ValueError("Inconsistent summary counts")
        return [3 if not total else 0 if total == successes else 1, total, successes, failed], failures
    except ValueError as exc:
        raise APIError(409, "classic_log_incomplete", "A summary is incomplete. Retry after the next log update.") from exc


def inspect_log(path, allowed, reference=None, *, require_counts=False):
    try:
        raw, info = read_artifact_bytes(Path(path), allowed)
    except FileNotFoundError:
        return "", None, [], {}
    if reference is not None and abs(info.st_mtime - reference) > 3 * DAY:
        raise APIError(409, "classic_log_outdated",
                       "A summary is outside the Classic date window. Select Include older logs and apply filters to refresh it.")
    text = raw.decode("utf-8", errors="replace")
    if require_counts:
        status, failed = checked_summary(text)
        return text, sha256(raw).hexdigest(), status, failed
    total_match = next((match for line in text.splitlines() if (match := TOTALS.match(line))), None)
    if total_match:
        total, passed, failed = (int(field or 0) for field in total_match.groups())
        status = [3 if not total else 0 if total == passed and not failed else 1, total, passed, failed]
    else:
        status = [2, 0, 0, 0]
    return text, sha256(raw).hexdigest(), status, summary_failures(text)


def log_template(template, day, view, options):
    resolved = re.sub(r"(?<=[./])DAY(?=[./]|$)", lambda _: day, template)
    resolved = re.sub(r"(?<=[./])VIEW(?=[./])", lambda _: view, resolved, count=1)
    resolved = re.sub(r"(?<=[./])OPTIONS(?=[./])", lambda _: Path(options).name, resolved, count=1)
    return absolute(resolved)


def initialize(defined, cache_dir, codes):
    source = json.loads(read_regular(defined, 1024 * 1024), object_pairs_hook=unique_keys)
    if (not isinstance(source, dict) or set(source) - {"schema", "title", "rows", "menu", "old_log", "show_setup",
                                                        "known_failures", "hide_known"}
            or source.get("schema") != "opencti.classic-definition/v1"
            or not isinstance(source.get("rows"), list) or not source["rows"]):
        raise ValueError("Expected a Classic v1 schedule definition with at least one row.")
    identity = absolute(str(defined.resolve(strict=True)))
    defaults = {key: source.get(key, False) for key in ("old_log", "show_setup")}
    schedule = {"schema": "opencti.classic-schedule/v2", "schedule": identity, "defaults": defaults,
                "title": source.get("title", "Schedule"), "menu": source.get("menu", {}), "rows": []}
    snapshot = {"schema": "opencti.classic-failures/v2", "schedule": identity, "cache_dir": str(cache_dir),
                "known_failures": source.get("known_failures", False), "hide_known": source.get("hide_known", False),
                "annotations": [], "codes": failure_codes(codes), "buckets": []}
    for row in source["rows"]:
        if (not isinstance(row, dict) or not {"options", "log", "days"} <= row.keys()
                or set(row) - {"options", "log", "days", "view", "tag", "color", "actions", "keywords"}
                or not isinstance(row["days"], list) or not row["days"] or any(day not in DAYS[:-1] for day in row["days"])):
            raise ValueError("Each schedule row needs options, an absolute log template, and scheduled weekdays.")
        options, view = absolute(row["options"]), checked_text(row.get("view", ""))
        template = absolute(row["log"])
        logs = {day: log_template(template, day, view, options) for day in DAYS}
        schedule["rows"].append({"options": options, "view": view, "tag": row.get("tag", view), "logs": logs,
                                 "color": row.get("color", ""), "actions": row.get("actions", "")})
        cells = {day: {"log": logs[day], "failures": [], "status": [], "sha256": None, "reruns": []} for day in DAYS[:-1]}
        snapshot["buckets"].append({"options": options, "view": view, "days": list(dict.fromkeys(row["days"])),
                                    "keywords": row.get("keywords", []), "known": [], "cells": cells})
    validate_schedule(schedule)
    validate_snapshot(snapshot, schedule)
    return schedule, snapshot


def refresh_snapshot(snapshot, allowed, *, weekday=None, reference=None):
    current, annotations = {}, records(snapshot["annotations"])
    seen = 0
    for bucket in snapshot["buckets"]:
        cells = bucket["cells"]
        active = {cells[day]["log"] for day in bucket["days"]}
        for day in bucket["days"]:
            if weekday is not None and day != weekday:
                continue
            cell = cells[day]
            path = cell["log"]
            if path not in current:
                current[path] = inspect_log(path, allowed, reference, require_counts=weekday is not None)
            text, digest, status, failed = current[path]
            if weekday is not None and not digest:
                if cell["sha256"] or cell["failures"] or cell["reruns"]:
                    raise APIError(409, "classic_log_missing", "A previous summary is missing. Restore it before refreshing.")
                continue
            previous = ({item["test"]: item for item in cell["failures"]}
                        if digest and cell["sha256"] == digest else {})
            work = Path(log_header(text).get("TEST_WORK_DIR", ""))
            entries = []
            for test, result in sorted(failed.items()):
                item = previous.get(test)
                # Diagnostics may appear or change after the summary. Retain a
                # saved message only for the same summary and verdict.
                message = diagnostic(work, test, result, allowed, stream=True)
                if item is None or item["type"] != result:
                    item = {"test": test, "type": result, "code": snapshot["codes"].get(result),
                            "message": message, "has_message": bool(message), "comment": "", "date": ""}
                elif message:
                    item = {**item, "message": message, "has_message": True}
                entries.append({**item, "known": known_failure(item, annotations, active)})
            reruns = [str(file) for file in directory_files(work, allowed)
                      if re.fullmatch(r"rerun\..*\.log", file.name) and not file.is_symlink() and file.is_file()]
            cell.update(sha256=digest, status=status, failures=entries, reruns=reruns)
            seen += len(entries)

    return {"logs_with_evidence": sum(record[1] is not None for record in current.values()), "failure_rows": seen}


def refresh(schedule_file, seed, output, allowed):
    schedule = load(schedule_file)
    snapshot = load_snapshot(seed, schedule)
    if "annotations" not in snapshot:
        raise ValueError("Seed the refresh with an editable Classic v2 failure export.")
    if output.resolve() == schedule_file.resolve():
        raise ValueError("The failure snapshot must have a separate output path.")
    result = refresh_snapshot(snapshot, allowed)
    save_snapshot(output, snapshot, schedule)
    return result


def save_snapshot(output, snapshot, schedule=None):
    if schedule is not None:
        validate_snapshot(snapshot, schedule)
    data = encode(snapshot)
    if len(data) > MAX_BYTES:
        raise ValueError("The refreshed Classic failure snapshot exceeds 8 MiB.")
    atomic_write(output, data, mode=0o600)


class ClassicRefresh:
    """Publish private weekday refreshes without changing the operator's export."""

    def __init__(self, failures, names, state):
        self.failures = failures
        self.names = set(names)
        self.root = state / "classic-refresh"
        if not failures.files or len(self.names) != len(names) or not self.names <= failures.paths.keys():
            raise ValueError("--classic-refresh requires distinct registered failure names and --classic-artifact-root")
        self.roots = failures.files.roots
        for name in self.names:
            seed = load_snapshot(failures.paths[name], failures.schedules.schedules[name])
            if "annotations" not in seed:
                raise ValueError("--classic-refresh requires a v2 failure export")
            for bucket in seed["buckets"]:
                if any(not any(root in Path(bucket["cells"][day]["log"]).parents for root in self.roots)
                       for day in bucket["days"]):
                    raise ValueError("Register artifact roots for all scheduled summaries before enabling refresh")
        if self.root.is_symlink():
            raise ValueError("Use a private Classic refresh directory")
        failures.refresher = self

    def current(self, name):
        schedule = self.failures.schedules.schedules[name]
        source = self.failures.paths[name]
        seed = read_snapshot(source, schedule)
        if "annotations" not in seed:
            raise APIError(409, "classic_refresh_seed", "Restore the v2 failure export.")
        # A replacement export, schedule or set of approved roots invalidates the
        # working copy. Neither the browser nor an entry in the export picks a target.
        key = sha256(encode([name, str(source), schedule, list(map(str, self.roots)), seed])).hexdigest()
        target = self.root / (key + ".json")
        if self.root.is_symlink() or target.is_symlink():
            raise APIError(409, "classic_refresh_link", "Restore the private Classic refresh directory.")
        try:
            raw = read_regular(target)
        except FileNotFoundError:
            return target, seed
        except (OSError, ValueError) as exc:
            raise APIError(503, "classic_refresh_unavailable", "Check the private Classic refresh file.") from exc
        try:
            data = validate_snapshot(json.loads(raw), schedule)
            if "annotations" not in data:
                raise ValueError("Private refreshes require editable failure metadata")
        except (ValueError, RecursionError):
            # Older builds could publish an invalid companion path. Serve
            # the verified export until a successful, explicit refresh.
            data = seed
        return target, data

    @staticmethod
    def revision(data):
        return sha256(encode(data)).hexdigest()

    def resolve(self, path, query):
        match = re.fullmatch(r"/v1/classic-failures/([a-zA-Z0-9_-]{1,64})/refresh", path)
        if not match or match[1] not in self.names:
            return None
        if query:
            raise APIError(400, "invalid_refresh", "Use the registered refresh action without query parameters.")
        return Route(write=lambda body: self.write(match[1], body), json_body=True)

    def write(self, name, body):
        if (set(body) != {"day", "force", "revision"} or body["day"] not in DAYS[:-1]
                or type(body["force"]) is not bool or not valid_digest(body["revision"])):
            raise APIError(400, "invalid_refresh", "Choose a weekday and a current failure report.")
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            if self.root.is_symlink():
                raise OSError("Invalid refresh directory")
            editor = self.failures.editor
            with editor.lock() if editor else nullcontext():
                fd = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "r+b") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    return self.publish(name, body["day"], body["force"], body["revision"])
        except APIError:
            raise
        except (OSError, ValueError, OverflowError, RecursionError) as exc:
            raise APIError(503, "classic_refresh_failed",
                           "Could not refresh the report. Check the registered roots, logs and storage.") from exc

    def publish(self, name, day, force, revision):
        target, data = self.current(name)
        if not any(day in bucket["days"] for bucket in data["buckets"]):
            raise APIError(400, "invalid_refresh_day", "No tests are scheduled for this day.")
        stale = APIError(409, "stale_refresh", "The report has changed. Reload it before refreshing.")
        if self.revision(data) != revision:
            raise stale
        reference = None
        if not force:
            # Match update_cache's elapsed-day headings, including DST transitions.
            epoch = int(time())
            for offset, label in enumerate(week(epoch)["headers"][1:]):
                if label[:3].lower() == day:
                    reference = epoch - offset * DAY
                    break
            if reference is None:
                raise APIError(409, "classic_refresh_calendar", "No Classic calendar slot matches the selected day.")
        result = refresh_snapshot(data, self.roots, weekday=day, reference=reference)
        if not result["logs_with_evidence"]:
            raise APIError(409, "classic_log_missing", "No summary is available for this day.")
        current, previous = self.current(name)
        if current != target or self.revision(previous) != revision:
            raise stale
        try:
            save_snapshot(target, data, self.failures.schedules.schedules[name])
        except ValueError as exc:
            raise APIError(409, "classic_refresh_invalid",
                           "The refreshed report is invalid. Check the summary and rerun filenames.") from exc
        return {"day": day, **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", type=Path, required=True, help="registered schedule JSON, created with --definition")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--seed", type=Path, help="editable v2 failure snapshot")
    source.add_argument("--definition", type=Path, help="initialize a new schedule and snapshot from a native JSON definition")
    parser.add_argument("--codes", type=Path, default=Path(__file__).resolve().parents[1] / "conf/TestResultTypes.conf",
                        help="Classic result code registry when initializing")
    parser.add_argument("--output", type=Path, required=True, help="private failure JSON to publish atomically")
    parser.add_argument("--artifact-root", action="append", required=True, help="absolute log/work root, repeatable")
    args = parser.parse_args()
    try:
        allowed = roots(args.artifact_root)
        if args.definition:
            if args.schedule.resolve() == args.output.resolve() or any(path.exists() or path.is_symlink()
                                                                      for path in (args.schedule, args.output)):
                raise ValueError("Choose two distinct new output paths for initialization.")
            schedule, snapshot = initialize(args.definition, args.output.resolve().parent, args.codes)
            result = refresh_snapshot(snapshot, allowed)
            schedule_bytes = encode(schedule)
            if len(schedule_bytes) > 1024 * 1024:
                raise ValueError("The registered Classic schedule exceeds 1 MiB.")
            save_snapshot(args.output, snapshot, schedule)
            atomic_write(args.schedule, schedule_bytes, mode=0o600)
        else:
            result = refresh(args.schedule, args.seed, args.output, allowed)
    except (OSError, ValueError, OverflowError) as exc:
        parser.exit(1, f"Classic refresh failed: {exc}\n")
    print(encode(result).decode(), end="")


if __name__ == "__main__":
    main()
