#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate or run a trusted Classic CTI schedule."""

import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import shlex
import signal
import stat
import subprocess
import sys
from time import ctime, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from classic_operator import DAYS, ROOT, read_input


def path_for(row, field, day):
    path = re.sub(r"(?<=[./])DAY(?=[./]|$)", day.lower(), row[field])
    for token, value in (("VIEW", row["VIEW"]), ("OPTIONS", Path(row["OPTIONS"]).name)):
        path = re.sub(r"(?<=[./])" + token + r"(?=[./])", lambda _: value, path, count=1)
    return path


def validate(row, cleartool):
    valid = True
    option = row["OPTIONS"]
    if not Path(option).exists() or not option:
        print(f">> Options file does not exist: {option}")
        valid = False
    if row["VIEW"]:
        try:
            code = subprocess.run([cleartool, "startview", row["VIEW"]], check=False).returncode
        except OSError:
            code = 1
        if code:
            print(f">> VIEW {row['VIEW']} does not exist or can't be started for {option}")
            valid = False
    for name in ("WORKDIR", "LOGNAME"):
        if row[name] and not Path(row[name]).is_absolute():
            print(f">> {name} for options {option} must begin with /")
            valid = False
    if row["ACTIONS"].strip():
        print(f">> ACTIONS are: {row['ACTIONS'].strip()}")
    if not isinstance(row["DAYS"], list):
        print(f">> DAYS must be a list reference, for options {option}")
        return False
    for day in row["DAYS"]:
        if day not in DAYS:
            print(f">> DAYS contains invalid day {day}, for options {option}")
            valid = False
        work, log = path_for(row, "WORKDIR", day), path_for(row, "LOGNAME", day)
        if not work or not Path(work).is_dir():
            print(f">> Work directory does not exist: {work}")
            valid = False
        if not Path(log).is_file():
            print(f">> Log file does not exist: {log}")
            valid = False
    return valid


def exact_rows(rows, selectors):
    """The dashboard binds absolute OPTIONS and VIEW, never basename or WRKROOT."""
    targets = set(selectors)
    if not targets or len(targets) != len(selectors):
        raise ValueError("Select one or more distinct options and view pairs")
    chosen, seen = [], set()
    for row in rows:
        if "," in row["OPTIONS"]:
            raise ValueError("An options path containing a comma is ambiguous for exact selection")
        key = row["OPTIONS"] + "," + row["VIEW"]
        if key in targets:
            if key in seen:
                raise ValueError("Duplicate options and view in the selected schedule")
            chosen.append(row)
            seen.add(key)
    if targets != seen:
        raise ValueError("The selected options and view no longer match this schedule")
    return chosen


def check_revision(schedule, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest) or sha256(schedule.read_bytes()).hexdigest() != digest:
        raise ValueError("The approved schedule revision changed. Refresh the export and site approval.")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def launch_digest(data):
    """Pin the evaluated schedule, including a site's environment-derived settings."""
    environment = {key: os.environ.get(key) for key in ("CTI_GROUPS", "WRKROOT", "CLEARCASE_ROOT", "CTI_CLEARTOOL")}
    local = [row["MACHINE"] in ("", os.uname().nodename) for row in data["rows"]]
    return digest([data, environment, local])


def compact_selection(rows, indices, expected):
    """Reconstruct long selections only if they match the reviewed options and views."""
    if not indices or not all(re.fullmatch(r"[0-9]{1,8}", part) for part in indices.split(",")):
        raise ValueError("Expected comma-separated row indices")
    selected = [int(part) for part in indices.split(",")]
    if selected != sorted(set(selected)) or selected[-1] >= len(rows):
        raise ValueError("Schedule row indices must be distinct, ordered and in range")
    pairs = [rows[i]["OPTIONS"] + "," + rows[i]["VIEW"] for i in selected]
    if digest(pairs) != expected:
        raise ValueError("The selected schedule rows changed. Refresh the export and site approval.")
    return pairs


def matches(row, tag, args):
    if tag not in (row["VIEW"], row["WRKROOT"]):
        reason = f"tag mismatch: {tag} vs. {row['VIEW']} or {row['WRKROOT']}"
    elif not args.ignore_days and not isinstance(row["DAYS"], list):
        raise ValueError(f"DAYS must be a list for {row['OPTIONS']}")
    elif not args.ignore_days and args.day.lower() not in row["DAYS"]:
        reason = f"day mismatch: {args.day} vs. {' '.join(row['DAYS'])}"
    elif args.key and args.key != row["KEY"]:
        reason = f"test key mismatch: {args.key} vs. {row['KEY']}"
    else:
        return True
    if args.trace:
        print("-- " + reason)
    return False


def invocation(row, data, args, work, log):
    home = Path(data["home"])
    distributed = bool(row["DISTRIBUTED"] and row["DISTRIBUTED"] != "0")
    actions = row["ACTIONS"]
    if args.dryrun:
        actions = re.sub(r"(?<!\S)(?:clean\s+(?:run|validate)|run|clean|validate)(?!\S)",
                         "test_setting", actions, count=1)
    if not re.search(r"(?:^|\s)(?:-m(?:\s|$)|-nomail(?:\s|$)|SEND_LOG=)", actions):
        actions += " -nomail"
    launch = shlex.join([str(home / "bin/TM.pl"), "-d" if distributed else "-nod",
                         "-w", work, "-l", log, "-f", row["OPTIONS"]])
    # ACTIONS belongs to the trusted site schedule and can contain shell quoting.
    launch += " " + actions.strip()
    for name, value in (("WRKROOT", row["WRKROOT"] or os.environ.get("WRKROOT")),
                        ("CTI_GROUPS", os.environ.get("CTI_GROUPS"))):
        if value is not None:
            launch = f"{name}={shlex.quote(value)} {launch}"
    if row["VIEW"]:
        launch = shlex.join([str(home / "bin/inview.sh"), row["VIEW"]]) + " " + launch
    if not distributed and row["MACHINE"] not in ("", os.uname().nodename):
        launch = shlex.join(shlex.split(data["shell"] or "ssh") + [row["MACHINE"], launch])
    return launch


def new_output(path):
    """Never follow or truncate a pre-existing output. Preserve the previous run."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o640)
    except FileExistsError:
        prior = path.lstat()
        if not stat.S_ISREG(prior.st_mode) or prior.st_nlink != 1:
            raise ValueError(f"Refusing a linked or non-regular TM output: {path}")
        archive = path.with_name(path.name + ".previous-" + token_hex(12))
        # link() exclusively reserves the archive name, never replacing an older log.
        os.link(path, archive, follow_symlinks=False)
        if not os.path.samestat(prior, archive.lstat()) or not os.path.samestat(prior, path.lstat()):
            raise ValueError(f"TM output changed during rotation: {path}")
        path.unlink()
        print(f"Previous TM output retained at {archive}", flush=True)
        fd = os.open(path, flags, 0o640)
    return os.fdopen(fd, "wb")


def description(row, work, log):
    return [
        f"  options file:   {row['OPTIONS']}", f"  tag:            {row['WRKROOT']}",
        f"  host:           {'distributed' if row['DISTRIBUTED'] and row['DISTRIBUTED'] != '0' else row['MACHINE']}",
        f"  work directory: {work}", f"  log file:       {log}", f"  key:            {row['KEY']}",
        "----------------------------------",
    ]


def run(rows, data, args, tag, schedule):
    children, descriptions = [], []
    success = True
    try:
        for row in rows:
            if args.no_match:
                tag = row["WRKROOT"] or row["VIEW"]
            if not matches(row, tag, args):
                continue
            work, log = path_for(row, "WORKDIR", args.day), path_for(row, "LOGNAME", args.day)
            command = invocation(row, data, args, work, log)
            descriptions.extend(description(row, work, log))
            if args.debug:
                print("--------------------------------------")
                for key, value in sorted(row.items()):
                    display = "(" + "".join(f"{entry} " for entry in value) + ")" if isinstance(value, list) else f"'{value}'"
                    print(f"  {key}: {display}")
            output = Path(log + ".tmout")
            display = f"{command} > {shlex.quote(str(output))} 2>&1"
            if args.debug or args.dryrun:
                print(display)
            else:
                Path(log).parent.mkdir(exist_ok=True)
                with new_output(output) as stream:
                    child = subprocess.Popen(["/bin/sh", "-c", command], stdout=stream, stderr=subprocess.STDOUT)
                children.append(child)
                print(f"PID({child.pid}): {display}", flush=True)
                sleep(5)
        if args.m and descriptions:
            name = Path(sys.argv[0]).name
            count = descriptions.count("----------------------------------")
            message = "\n".join([f"\nThis is an automatically generated message by '{name}' script.\n\n",
                                 f"[{ctime()}] {name}: {count} tests started for tag {tag} using {schedule} schedule\n",
                                 *descriptions]) + "\n"
            if args.debug:
                print(message, end="")
            if not args.debug and not args.dryrun:
                recipients = shlex.split(args.m)
                if any(recipient.startswith("-") for recipient in recipients):
                    raise ValueError("mail recipients must be addresses")
                subprocess.run(["mailx", "-s", f"tests started in view {tag} using {schedule} schedule", *recipients],
                               input=message, text=True, check=False)
    finally:
        for child in children:
            code = child.wait()
            if code:
                success = False
            print(f"PID({child.pid}) completed with return code {max(0, code)}", flush=True)
    return success


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-s", required=True, type=Path, help="Classic schedule file")
    parser.add_argument("-v", help="view used to match the schedule")
    parser.add_argument("-w", help="work root used to match the schedule, ahead of -v")
    parser.add_argument("-day", "--day", default=DAYS[datetime.now().weekday()])
    parser.add_argument("-key", "--key")
    parser.add_argument("-m", help="send launch summary to these addresses")
    parser.add_argument("--exact-view", action="store_true", help="require exact absolute OPTIONS,VIEW pairs")
    parser.add_argument("--schedule-sha256", help="required approved schedule digest for exact selection")
    parser.add_argument("--launch-sha256", help="approved expanded launch settings for exact selection")
    parser.add_argument("--row-indices", help="compact zero-based indices for an oversized exact selection")
    parser.add_argument("--selection-sha256", help="digest of exact options and view pairs for compact selection")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--approval", action="store_true", help="print the site approval digests without launching TM")
    mode.add_argument("-run", "--run", action="store_true")
    mode.add_argument("-validate", "--validate", action="store_true")
    for name in ("no_match", "ignore_days", "debug", "dryrun", "trace"):
        parser.add_argument("-" + name, "--" + name, action="store_true")
    parser.add_argument("subset", nargs="*", metavar="OPTIONS,TAG")
    args = parser.parse_args()
    if (args.exact_view != (args.schedule_sha256 is not None)
            or args.exact_view != (args.launch_sha256 is not None) or args.exact_view and args.approval):
        parser.error("Use --exact-view with both --schedule-sha256 and --launch-sha256 for run or validate.")
    if args.row_indices is not None or args.selection_sha256 is not None:
        if not (args.exact_view and args.row_indices and args.selection_sha256 and not args.subset):
            parser.error("Use both compact selection flags with --exact-view and no trailing selectors.")
    os.umask(0o002)
    for sig in (signal.SIGHUP, signal.SIGQUIT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_IGN)

    try:
        schedule = args.s
        if not schedule.is_absolute() and not schedule.exists():
            schedule = Path(os.environ.get("CTI_HOME", ROOT)) / "conf" / schedule
        if Path(str(schedule) + ".frozen").exists():
            parser.exit(1, "This schedule file is frozen !\n")
        if not schedule.is_file():
            parser.exit(1, f"Schedule file: {schedule} not found.\n")
        schedule = schedule.absolute()
        if args.approval:
            args.schedule_sha256 = sha256(schedule.read_bytes()).hexdigest()
        elif args.exact_view:
            check_revision(schedule, args.schedule_sha256)
        data = read_input("--operator-schedule", schedule)
        if args.exact_view or args.approval:
            check_revision(schedule, args.schedule_sha256)
            resolved = launch_digest(data)
            if args.approval:
                print(json.dumps({"sha256": args.schedule_sha256, "launch_sha256": resolved}))
                return
            if resolved != args.launch_sha256:
                raise ValueError("The expanded launch settings changed. Refresh the export and site approval.")
            if args.row_indices:
                args.subset = compact_selection(data["rows"], args.row_indices, args.selection_sha256)
            data["rows"] = exact_rows(data["rows"], args.subset)
        view, cleartool = args.v, data["cleartool"]
        if not view and cleartool and Path(cleartool).is_file():
            view = subprocess.run([cleartool, "pwv", "-short"], stdout=subprocess.PIPE,
                                  text=True, check=False).stdout.strip()
        tag = args.w or os.environ.get("WRKROOT") or view or ""
        rows = data["rows"]
        if args.subset:
            print("The following subset of tests will be processed:")
            for entry in args.subset:
                print(f"  {entry}")
            if not args.exact_view:
                subset = set(args.subset)
                rows = [row for row in rows if any(f"{Path(row['OPTIONS']).name},{row[field]}" in subset
                                                   for field in ("WRKROOT", "VIEW"))]
        if args.validate:
            success = True
            for row in rows:
                if args.subset and not args.exact_view:
                    for field in ("WRKROOT", "VIEW"):
                        print(f"Validating {row['OPTIONS']},{row[field]}")
                else:
                    print(f"Validating {row['OPTIONS']}")
                if not validate(row, cleartool):
                    success = False
                if not args.subset:
                    print()
        else:
            success = run(rows, data, args, tag, schedule)
        if not success and args.exact_view:
            parser.exit(1, "Classic validation or Test Manager reported an error.\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
