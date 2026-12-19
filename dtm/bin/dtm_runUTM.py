#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Run one Classic dTM unit using the saved TMEnv and Java worker protocol."""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from dtm_classic import task_identity

EXPORT = re.compile(r'export ([a-zA-Z_][a-zA-Z0-9_]*)="(.*)"')
VARIABLE = re.compile(r"\$\{(CTI_GROUPS|CTI_HOME|WRKROOT)\}|\$(CTI_GROUPS|CTI_HOME|WRKROOT)\b")


def restore(path):
    env = dict(os.environ)
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = EXPORT.fullmatch(line)
        if match is None:
            raise ValueError("Invalid export in the saved TMEnv.")
        name, value = match.groups()
        env[name] = VARIABLE.sub(lambda m: env.get(m[1] or m[2], ""), value)
    return env


HOME = Path(__file__).resolve().parents[2]


def open_log(work, task):
    # A Java retry must never truncate a previous task log or follow a link.
    for n in range(1000):
        name = f"runUTM.out.{task}" + (f".retry-{n}" if n else "")
        try:
            return (work / name).open("x", encoding="utf-8")
        except FileExistsError:
            continue
    raise ValueError("Too many saved dispatch logs")


def site_worker(work, group, task, unit, stop, log):
    """Run a trusted site's saved TMEnv. Never reinterpret its values as shell commands."""
    env = restore(work / "TMEnv")
    if env.get("TEST_WORK_DIR") != os.fspath(work):
        raise ValueError("TEST_WORK_DIR differs from the scheduled work directory.")
    env.update(SHELL="/bin/sh", DTM_GROUP_ID=group, DTM_TASK_ID=task)
    drivers = Path(env["CTI_HOME"]) / "Scripts/drivers"
    packaged = (HOME / "cti/release-tests.json").is_file()
    # Old TM.pl jobs predate the driver field. Preserve their configured driver
    # in a full Classic installation only. Never fall back on a Python error.
    classic = not packaged and (drivers / "meta-driver.pl").is_file()
    mode = env.get("DTM_WORKER_DRIVER", "classic" if classic else "python")
    if mode == "python":
        command = [sys.executable, "-B", str(drivers / "meta-driver.py")]
    elif mode == "classic" and classic:
        command = [str(drivers / "meta-driver.pl")]
    else:
        raise ValueError("Unavailable dTM worker driver")
    marker = work / "TMmsgs" / f"dtm_cancel.{task}"
    if stop.is_set() or os.path.lexists(marker):
        return 5
    child = subprocess.Popen([*command, "-unit", unit, "-uid", task], env=env,
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    while child.poll() is None:
        if stop.wait(0.1) or os.path.lexists(marker):
            # Terminate the whole unit, including a driver still running hooks.
            try:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            return 5
    if stop.is_set() or os.path.lexists(marker):
        return 5
    # Verdicts (including a diagnosed unit failure) are carried by TMmsgs.
    if mode == "classic":
        return 0
    if child.returncode == 5:
        return 5
    return 0 if child.returncode in (0, 17) else 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-id", required=True)
    parser.add_argument("-w", type=Path, required=True)
    parser.add_argument("--unit-pipes", type=int, nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--unit-mailbox", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--collect-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.collect_only and not args.unit_mailbox:
        parser.error("Collection requires a detached assignment")
    print(f"PID {os.getpid()}", flush=True)
    stop = Event()
    for name in ("SIGINT", "SIGQUIT", "SIGABRT", "SIGTERM"):
        signal.signal(getattr(signal, name), lambda *_: stop.set())
    try:
        group, task, unit = task_identity(args.id)
        if not args.w.is_absolute() or args.w.is_symlink():
            raise ValueError("Expected an absolute campaign directory")
        native = os.path.lexists(args.w / "dtm-group.json")
        os.umask(0o077 if native else 0o002)
        if native:
            sys.path.insert(0, str(HOME))
            from cti.dtm_worker import run_assignment
            worker = run_assignment
        else:
            worker = site_worker
        with open_log(args.w, task) as log:
            if args.unit_mailbox:
                if not native or args.unit_pipes:
                    raise ValueError("A mailbox requires a single staged native assignment")
                from cti.dtm_hosts import Engine
                from cti.dtm_mailbox import Mailbox
                from cti.snapshots import read_regular
                allocation = json.loads(read_regular(args.w / "units" / task / "allocation.json"))
                target = json.loads(sys.stdin.buffer.readline(16384))
                if "process" in allocation:
                    from cti.dtm_linux import LinuxHost, LinuxMailbox
                    from cti.worker_profiles import LinuxProfile, LIMITS
                    profile = LinuxProfile(allocation["linux_toolchain"], allocation["platform"], LIMITS)
                    channel = LinuxMailbox(LinuxHost(profile, target), allocation["process"])
                else:
                    engine = Engine(allocation["image"], target, platform=allocation["platform"])
                    channel = Mailbox(engine, allocation["container"])
                if args.collect_only and not allocation.get("offline_seconds"):
                    raise ValueError("Only staged batches can resume collection")
                channel.collect_only = args.collect_only
                code = worker(args.w, group, task, unit, stop, log, pipes=channel)
            elif args.unit_pipes:
                if not native or min(args.unit_pipes) < 3:
                    raise ValueError("Private worker pipes require a staged native assignment")
                code = worker(args.w, group, task, unit, stop, log, pipes=args.unit_pipes)
            else:
                code = worker(args.w, group, task, unit, stop, log)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        print(f"Command failed on {socket.gethostname()}: {error}", flush=True)
        code = 3
    print(f"%%RTN%% {code}", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
