#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Standalone remote benchmark limiter, copied with the replay recipe."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    if len(sys.argv) < 3 or not sys.argv[1].isdigit():
        print("Usage: dan_limit.py SECONDS COMMAND ...", file=sys.stderr)
        return 1
    timeout = int(sys.argv[1]) or None
    command = sys.argv[2:]
    pending = None

    def interrupt(number, frame):
        nonlocal pending
        pending = pending or number

    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(number, interrupt)
    try:
        child = subprocess.Popen(command, start_new_session=True)
    except OSError as error:
        print(error, file=sys.stderr)
        return 128 + pending if pending else 127

    def stop():
        for number in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, number)
            except ProcessLookupError:
                pass
            if number == signal.SIGTERM:
                time.sleep(0.1)
        child.wait()

    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        if pending:
            stop()
            return 128 + pending
        pid, status = os.waitpid(child.pid, os.WNOHANG)
        if pid:
            result = os.waitstatus_to_exitcode(status)
            child.returncode = result
            break
        if deadline is not None and time.monotonic() >= deadline:
            print(f"\nTimelimit exceeded for {' '.join(command)}\n", flush=True)
            stop()
            return 128 + signal.SIGTERM
        time.sleep(0.02)
    with Path("tmpfile").open("a") as log:
        print(f"Exit Status = {status}\n", file=log)
    return result if result >= 0 else 128 - result


if __name__ == "__main__":
    raise SystemExit(main())
