"""Refresh a registered Classic JSON failure snapshot from live summary logs."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

from lib.cti_artifact_cgi import MAX_BYTES, read_artifact_bytes, artifact_lines
from lib.cti_dashboard_metadata import failure_codes
from .api import unique_keys
from .classic_annotations import known_failure, records
from .classic_details import child_parts, log_header
from .classic_failures import load_snapshot, validate_snapshot
from .classic_files import encode, roots
from .classic_schedules import DAYS, TOTALS, absolute, load, summary_failures, text as checked_text, validate_schedule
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
                with artifact_lines(path, allowed, encoding) as lines:
                    message = diagnostic_lines(lines, suffix)
            else:
                raw, _ = read_artifact_bytes(path, allowed)
                message = diagnostic_lines(raw.decode(encoding, errors="replace").splitlines(keepends=True), suffix)
        except (OSError, OverflowError):
            continue
        if message:
            return message
    return ""


def inspect_log(path, allowed):
    try:
        raw, _ = read_artifact_bytes(Path(path), allowed)
    except FileNotFoundError:
        return "", None, [], {}
    text = raw.decode("utf-8", errors="replace")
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


def refresh_snapshot(snapshot, allowed):
    current, annotations = {}, records(snapshot["annotations"])
    seen = 0
    for bucket in snapshot["buckets"]:
        cells = bucket["cells"]
        active = {cells[day]["log"] for day in bucket["days"]}
        for day in bucket["days"]:
            cell = cells[day]
            path = cell["log"]
            if path not in current:
                current[path] = inspect_log(path, allowed)
            text, digest, status, failed = current[path]
            previous = ({item["test"]: item for item in cell["failures"]}
                        if digest and cell["sha256"] == digest else {})
            work = Path(log_header(text).get("TEST_WORK_DIR", ""))
            entries = []
            for test, result in sorted(failed.items()):
                item = previous.get(test)
                if item is None or item["type"] != result:
                    message = diagnostic(work, test, result, allowed)
                    item = {"test": test, "type": result, "code": snapshot["codes"].get(result),
                            "message": message, "has_message": bool(message), "comment": "", "date": ""}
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
    save_snapshot(output, snapshot)
    return result


def save_snapshot(output, snapshot):
    data = encode(snapshot)
    if len(data) > MAX_BYTES:
        raise ValueError("The refreshed Classic failure snapshot exceeds 8 MiB.")
    atomic_write(output, data, mode=0o600)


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
            save_snapshot(args.output, snapshot)
            atomic_write(args.schedule, schedule_bytes, mode=0o600)
        else:
            result = refresh(args.schedule, args.seed, args.output, allowed)
    except (OSError, ValueError, OverflowError) as exc:
        parser.exit(1, f"Classic refresh failed: {exc}\n")
    print(encode(result).decode(), end="")


if __name__ == "__main__":
    main()
