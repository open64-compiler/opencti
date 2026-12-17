#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Run one Classic dTM unit using the saved TMEnv and Java worker protocol."""

import argparse
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-id", required=True)
    parser.add_argument("-w", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o002)
    print(f"PID {os.getpid()}", flush=True)
    child = None

    def interrupt(number, frame):
        if child is not None:
            try:
                os.killpg(child.pid, number)
            except ProcessLookupError:
                pass
        print(f"Received {signal.Signals(number).name}: {args.id}\n%%RTN%% 5", flush=True)
        raise SystemExit(5)

    for name in ("SIGINT", "SIGQUIT", "SIGABRT", "SIGTERM"):
        signal.signal(getattr(signal, name), interrupt)
    try:
        group, task, unit = task_identity(args.id)
        env = restore(args.w / "TMEnv")
        if env.get("TEST_WORK_DIR") != os.fspath(args.w):
            raise ValueError("TEST_WORK_DIR differs from the scheduled work directory.")
        env.update(SHELL="/bin/sh", DTM_GROUP_ID=group, DTM_TASK_ID=task)
        driver = Path(env["CTI_HOME"]) / "Scripts/drivers/meta-driver.pl"
        with (args.w / f"runUTM.out.{task}").open("wb") as log:
            child = subprocess.Popen([str(driver), "-unit", unit, "-uid", task], env=env,
                                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            child.wait()
    except (OSError, ValueError, KeyError) as error:
        print(f"Command failed on {socket.gethostname()}: {error}\n%%RTN%% 3", flush=True)
        return 3
    # Java's return marker acknowledges the dispatch. The Classic driver
    # records its test status in TMmsgs and publishes the separate output log.
    print("%%RTN%% 0", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
