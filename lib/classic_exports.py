"""Shared Python Classic schedule and cache interoperability."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from lib.classic_data import (DAYS, UnsupportedClassic, classic_environment, log_path, perl_literal,
                              perl_truth, read_cache, read_schedule, schedule_payload)
from lib.cti_dashboard_metadata import failure_codes, week
from cti.classic_annotations import same_diagnostic
from cti.classic_details import log_header
from cti.classic_refresh import diagnostic
from cti.classic_schedules import summary_failures


def failure_entry(name, entry, codes):
    kind = entry.get("ERR_TYPE") or ""
    return {"test": name, "type": kind, "code": codes.get(kind),
            "message": entry.get("ERR_MSG") if entry.get("ERR_MSG") is not None else "",
            "comment": entry.get("ERR_COMM") if entry.get("ERR_COMM") is not None else "",
            "date": entry.get("ERR_COMM_DATE") if entry.get("ERR_COMM_DATE") is not None else ""}


def cache_directory(schedule, path, environment):
    return Path(schedule.variables.get("$SCHED_Cache_dir") or
                Path(environment["CTI_HOME"]) / "data" / (path.name + "..cache_dir"))


def failure_snapshot(schedule, path, environment, editable, *, days=DAYS, read_logs=True):
    cache_dir = cache_directory(schedule, path, environment)
    caches = {day: read_cache(cache_dir / f"errors.{day}.cache") for day in days}
    known = read_cache(cache_dir / "errors.known_failures.cache")
    codes = failure_codes(Path(environment["CTI_HOME"]) / "conf/TestResultTypes.conf")
    buckets = []
    for row in schedule.rows:
        active_logs = {log_path(row, day) for day in row["DAYS"]}
        annotated, cells, seen = [], {}, set()
        for day in days:
            log = log_path(row, day)
            annotations = known.get(log, {})
            if log not in seen:
                annotated.extend(failure_entry(name, value, codes) for name, value in sorted(annotations.items())
                                 if isinstance(value, dict))
                seen.add(log)
            result = caches[day].get(log, {})
            entries = []
            for name, value in sorted(result.items()):
                if not isinstance(value, dict):
                    continue
                entry = failure_entry(name, value, codes)
                if editable:
                    entry["has_message"] = value.get("ERR_MSG") is not None
                matched = False
                for prior_log in active_logs:
                    previous = known.get(prior_log, {}).get(name)
                    if previous:
                        if perl_truth(previous.get("ERR_MSG")):
                            matched |= same_diagnostic(previous["ERR_MSG"], value.get("ERR_MSG"))
                        else:
                            matched |= previous.get("ERR_TYPE") == value.get("ERR_TYPE")
                entry["known"] = matched
                entries.append(entry)
            digest, reruns = None, []
            if read_logs and Path(log).is_file():
                raw = Path(log).read_bytes()
                digest = sha256(raw).hexdigest()
                work = log_header(raw.decode("latin-1")).get("TEST_WORK_DIR")
                if work and Path(work).is_dir():
                    reruns = [str(p) for p in sorted(Path(work).glob("rerun.*.log")) if p.is_file()]
            cells[day] = {"log": log, "failures": entries, "status": result.get("STATUS") or [],
                          "sha256": digest, "reruns": reruns}
        keywords = row["KEYWORDS"].split(",") if row["KEYWORDS"] else []
        while keywords and not keywords[-1]:
            keywords.pop()
        buckets.append({"options": row["OPTIONS"], "view": row["VIEW"],
                        "days": [day for day in DAYS if day in row["DAYS"]], "keywords": keywords,
                        "known": sorted(annotated, key=lambda item: item["test"]), "cells": cells})
    result = {"schema": "opencti.classic-failures/v2" if editable else "opencti.classic-failures/v1",
              "schedule": str(path), "cache_dir": str(cache_dir),
              "known_failures": perl_truth(schedule.variables.get("$SCHED_known_failures")),
              "hide_known": perl_truth(schedule.variables.get("$SCHED_filterout_KF")), "buckets": buckets}
    if editable:
        result["codes"] = codes
        result["annotations"] = [
            {**failure_entry(name, value, codes), "has_message": value.get("ERR_MSG") is not None, "log": log}
            for log, bucket in sorted(known.items()) if isinstance(bucket, dict)
            for name, value in sorted(bucket.items()) if isinstance(value, dict)
        ]
    return result


def export(mode, path, root):
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Supply one absolute Classic schedule or cache file path")
    if mode == "--operator-cache":
        return read_cache(path)
    environment = classic_environment(root)
    path = path.resolve(strict=True)
    schedule = read_schedule(path, environment)
    if mode in ("--failures", "--editable-failures"):
        return failure_snapshot(schedule, path, environment, mode == "--editable-failures")
    return schedule_payload(schedule, path, environment, operator=mode == "--operator-schedule")


def legacy(root, script, args):
    # Only operator-run/Classic compatibility commands call this trusted
    # executable-input path. Native workers and dashboard APIs use JSON.
    print("Classic input needs the trusted executable Perl compatibility reader.", file=sys.stderr)
    interpreter = os.environ.get("CTI_PERL") or "perl"
    try:
        return subprocess.run([interpreter, root / script, *args]).returncode
    except OSError as error:
        print(f"Classic compatibility reader failed: {error}", file=sys.stderr)
        return 1


def export_main(root):
    args = sys.argv[1:]
    mode = args[0] if args and args[0] in ("--operator-schedule", "--operator-cache", "--failures", "--editable-failures") else ""
    paths = args[1:] if mode else args
    if len(paths) != 1:
        sys.exit("Usage: export-classic-schedule [--failures|--editable-failures|--operator-schedule|--operator-cache] /absolute/path")
    try:
        print(json.dumps(export(mode, Path(paths[0]), root), ensure_ascii=True, indent=2, sort_keys=True))
        return 0
    except UnsupportedClassic:
        return legacy(root, "tools/export-classic-schedule.pl", args)
    except (OSError, ValueError) as error:
        print(f"Classic export failed: {error}", file=sys.stderr)
        return 1


TOTALS = re.compile(r"^# TOTAL TESTS=(\d*),\s*PASS=(\d*),\s*FAIL=(\d*)", re.M)


def log_bucket(log, work, epoch, force):
    if not log.is_file():
        return None
    if not force and abs(log.stat().st_mtime - epoch) > 3 * 86400:
        return {"STATUS": [9, 0, 0, 0]}
    text = log.read_text(encoding="latin-1")
    status = [2, 0, 0, 0]
    for match in TOTALS.finditer(text):
        total, passed, failed = match.groups()
        nt, np, nf = int(total or 0), int(passed or 0), int(failed or 0)
        if nt == 0:
            status = [3, nt, passed, failed]
        elif nf == 0:
            status = [0 if nt == np else 1, nt, np, nf]
        else:
            # The old Data::Dumper output leaves PASS as a string when
            # the nonzero FAIL comparison short circuits the numeric check.
            status = [1, nt, passed, nf]
    data = {}
    for case, kind in summary_failures(text).items():
        entry = {"ERR_TYPE": kind}
        if work.is_absolute():
            message = diagnostic(work, case, kind, (work,), encoding="latin-1", stream=True)
            if message:
                entry["ERR_MSG"] = message
        data[case] = entry
    data["STATUS"] = status
    return data


def _cache_exists(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a single-link regular cache file: {path}")
    return True


def _commit_import(path, staged, backup, generations):
    # Validate every slot before moving anything. Keep the oldest generation
    # until the live rename succeeds, so even a late failure is reversible.
    slots = [path.with_name(f"{path.name}.bak{i}") for i in range(1, generations + 1)]
    retired = backup.with_name(backup.name + ".oldest")
    moves = [(backup, slots[0])]
    moves.extend((old, new) for old, new in zip(slots, slots[1:] + [retired]) if _cache_exists(old))
    undo = []
    try:
        for old, new in reversed(moves):
            old.replace(new)
            undo.append((new, old))
        staged.replace(path)
    except BaseException:
        for new, old in reversed(undo):
            new.replace(old)
        raise
    try:
        retired.unlink(missing_ok=True)
    except OSError as exc:
        # The live rename is the commit point. Reporting a failed import
        # now would invite another retry and consume a second backup.
        print(f"Import succeeded. Could not remove retired backup {retired}: {exc}", file=sys.stderr)


def publish_cache(path, data, *, generations=0):
    raw = ("$Cache_data = " + perl_literal(data) + ";\n").encode("latin-1")
    exists = _cache_exists(path)
    mode = stat.S_IMODE(path.stat().st_mode) & 0o777 if exists else 0o664
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cti-cache.", delete=False) as target:
        temporary = Path(target.name)
        backup = None
        try:
            target.write(raw)
            target.flush()
            os.fchmod(target.fileno(), mode)
            if generations:
                os.fsync(target.fileno())
            target.close()
            if exists:
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + f".{os.getpid()}.",
                                                 delete=False) as output:
                    backup = Path(output.name)
                    with path.open("rb") as source:
                        shutil.copyfileobj(source, output)
                    os.fchmod(output.fileno(), mode)
                    if generations:
                        output.flush()
                        os.fsync(output.fileno())
            if generations and backup:
                _commit_import(path, temporary, backup, generations)
            else:
                temporary.replace(path)
                backup = None  # Keep the independent backup for ordinary edits.
        finally:
            temporary.unlink(missing_ok=True)
            if backup:
                backup.unlink(missing_ok=True)


def open_cache_lock(path):
    # Classic cron and CGI accounts share the cache via their group. Apply
    # the original updater's umask only while creating directories and locks.
    previous = os.umask(0o002)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(path, flags | os.O_RDWR | os.O_CREAT, 0o664)
        except PermissionError:
            # An older updater may have created a 0644 lock. Reuse its inode
            # for flock without changing permissions or splitting the lock.
            fd = os.open(path, flags | os.O_RDONLY)
        return os.fdopen(fd, "rb")
    finally:
        os.umask(previous)


@contextmanager
def locked_cache(cache):
    with open_cache_lock(cache.with_name(f".{cache.name}.lock")) as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Cache lock must be a regular file with a single link")
        fcntl.flock(lock, fcntl.LOCK_EX)
        _cache_exists(cache)
        yield


def publish_import(source_cache, destination_cache, data):
    with locked_cache(destination_cache):
        if (not _cache_exists(source_cache) or
                (destination_cache.exists() and source_cache.samefile(destination_cache))):
            raise ValueError("Use a distinct source cache without symbolic links.")
        read_cache(destination_cache)  # Refuse to overwrite executable data.
        publish_cache(destination_cache, data, generations=7)


def update_cache(path, root, day=None, selected=None, force=False, epoch=None, replace=False):
    environment = classic_environment(root)
    schedule = read_schedule(path, environment)
    epoch = int(time.time() if epoch is None else epoch)
    today = DAYS[time.localtime(epoch).tm_wday]
    day = today if not day else DAYS[(DAYS.index(today) - 1) % 7] if day == "-1" else day.lower()
    if day not in DAYS:
        raise ValueError("Expected a weekday name or -1")
    # Legacy update_cache walks the eight elapsed-day headings after dropping
    # the first one, decrementing its timestamp once per preceding heading.
    for offset, stamp in enumerate(week(epoch)["headers"][1:]):
        if stamp.split()[0].lower() == day:
            break
    else:
        raise ValueError("Could not resolve weekday in Classic calendar")
    timestamp = epoch - offset * 86400
    directory = cache_directory(schedule, path, environment)
    cache = directory / f"errors.{day}.cache"
    with locked_cache(cache):
        data = {} if replace else read_cache(cache)
        selected_logs = {}
        for row in schedule.rows:
            if day not in row["DAYS"]:
                continue
            log = log_path(row, day)
            if selected and log != selected:
                continue
            selected_logs[log] = log_path(row, day, "WORKDIR")
            if selected:
                break
        for log, work in selected_logs.items():
            data.pop(log, None)
            result = log_bucket(Path(log), Path(work), timestamp, force)
            if result is not None:
                data[log] = result
        data["TIME_STAMP"] = stamp
        publish_cache(cache, data)


def cache_main(root, epoch=None):
    parser = argparse.ArgumentParser(description="Refresh a trusted Classic schedule cache")
    parser.add_argument("-day", "--day")
    parser.add_argument("-sched", "--sched", required=True, type=Path)
    parser.add_argument("-log", "--log")
    parser.add_argument("-forceit", "--forceit", action="store_true")
    parser.add_argument("--replace", action="store_true", help="rebuild the selected daily cache from an empty bucket map")
    args = parser.parse_args()
    try:
        update_cache(args.sched, root, day=args.day, selected=args.log, force=args.forceit, epoch=epoch, replace=args.replace)
        return 0
    except UnsupportedClassic:
        return legacy(root, "bin/www/update_cache.pl", sys.argv[1:])
    except (OSError, ValueError) as error:
        parser.exit(1, f"Classic cache update failed: {error}\n")
