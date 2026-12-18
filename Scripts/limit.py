#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Limit Classic command time and per-file size; preserve phase return conventions."""
import os
import re
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
from killtree import snapshot, descendants, deliver


def options(argv):
    settings = {"quiet": False, "tree": False, "timeout": 0, "size": None, "ok": 0,
                "signals": [signal.SIGTERM, signal.SIGALRM], "suicide": signal.SIGALRM}
    while argv and argv[0].startswith("-"):
        option, *argv = argv
        if option in ("-c", "-q", "-p", "-P"):
            if option == "-q":
                settings["quiet"] = True
            if option in ("-p", "-P"):
                settings["tree"] = option == "-P"
            continue
        match = re.fullmatch(r"-([efmszZ])(\d+(?:,\d+)*)", option)
        if not match:
            raise ValueError(f'Unrecognized option "{option}"')
        key, value = match.groups()
        if key == "z":
            settings["signals"] = list(map(int, value.split(",")))
        else:
            field = {"e": "ok", "f": "size", "m": "timeout", "s": "timeout", "Z": "suicide"}[key]
            settings[field] = int(value) * (60 if key == "m" else 1)
    if not argv:
        raise ValueError("No command provided")
    if any(number <= 0 or number not in signal.valid_signals() for number in (*settings["signals"], settings["suicide"])):
        raise ValueError("Invalid signal number")
    return settings, argv


def terminate(process, settings, tracked):
    # The group is created exclusively for this attempt. Tree mode also
    # follows descendants that establish their own process groups.
    errors = []
    if settings["tree"]:
        try:
            tracked.update(descendants(snapshot(), process.pid))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            errors.append(error)
    for number in [*settings["signals"], signal.SIGKILL]:
        if number == signal.SIGKILL:
            time.sleep(0.1)
        try:
            os.killpg(process.pid, number)
        except ProcessLookupError:
            pass
        if settings["tree"]:
            try:
                deliver(tracked, number)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                errors.append(error)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    if errors:
        raise OSError(f"Could not completely enumerate or signal the process tree: {errors[0]}")


def run(config, argv):
    if config["size"] is not None and not sys.platform.startswith("cygwin"):
        argv = ["/bin/sh", "-c", 'ulimit -f "$1" || exit 143; shift; exec "$@"',
                "limit", str(config["size"]), *argv]
    pending = None
    previous = {}

    def interrupt(number, frame):
        nonlocal pending
        pending = pending or number

    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGALRM):
        previous[number] = signal.signal(number, interrupt)
    try:
        try:
            process = subprocess.Popen(argv, start_new_session=True)
        except OSError as error:
            print(f"limit: could not execute program ({error.strerror})", file=sys.stderr)
            return 128 + pending if pending else 1
        tracked = {}
        deadline = time.monotonic() + config["timeout"] if config["timeout"] else None
        while True:
            if config["tree"]:
                try:
                    tracked.update(descendants(snapshot(), process.pid))
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    terminate(process, {**config, "tree": False}, tracked)
                    raise OSError(f"Cannot enumerate limited process tree: {error}") from error
            if pending:
                terminate(process, config, tracked)
                return 128 + pending
            status = process.poll()
            if status is not None:
                break
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                if not config["quiet"]:
                    print(f"limit: program exceeded {config['timeout']} seconds", file=sys.stderr)
                terminate(process, config, tracked)
                return 128 + config["suicide"]
            try:
                process.wait(timeout=min(0.05, remaining) if remaining is not None else 0.05)
            except subprocess.TimeoutExpired:
                pass
        if status < 0:
            if not config["quiet"]:
                print(f"limit: program killed by signal {-status}", file=sys.stderr)
            terminate(process, config, tracked)
            return 128 - status
        if status and status != config["ok"] and not config["quiet"]:
            print(f"limit: program returned status {status}", file=sys.stderr)
        return status
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def main():
    if sys.argv[1:] == ["-version"]:
        return 0
    try:
        config, argv = options(sys.argv[1:])
        return run(config, argv)
    except (OSError, ValueError) as error:
        print(f"limit: {error}", file=sys.stderr)
        print("Usage: limit [-q] [-p|-P] [-sSECONDS|-mMINUTES] [-fBLOCKS] [-eSTATUS] [-zSIGNALS] [-ZSIGNAL] COMMAND ...", file=sys.stderr)
        return 143


if __name__ == "__main__":
    raise SystemExit(main())
