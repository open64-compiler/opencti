#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Terminate a Classic dTM worker's local processes."""

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from dtm_classic import ClassicConfig, task_identity


@dataclass(frozen=True)
class Process:
    parent: int
    started: str
    command: str


def processes():
    lines = subprocess.check_output(["/bin/ps", "-axww", "-o", "uid=,pid=,ppid=,lstart=,command="],
                                   text=True, errors="replace").splitlines()
    result = {}
    for line in lines:
        fields = line.split(None, 8)
        if len(fields) == 9 and int(fields[0]) == os.getuid():
            result[int(fields[1])] = Process(int(fields[2]), " ".join(fields[3:8]), fields[8])
    return result


def ancestors(table, pid):
    seen = set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid = table[pid].parent
    return seen


def selected(table, identity=None, pid=None, orphaned=False, all_processes=False):
    excluded = ancestors(table, os.getpid()) | {0, 1, os.getpid(), os.getppid()}
    for current, info in table.items():
        executable = Path(info.command.split()[0]).name
        if (executable in {"java", "ps", "Xvnc", "ttsession", "Xsession", "mozilla", "dtterm", "hpterm", "-ksh"}
                or executable.startswith("loadd.")):
            excluded.add(current)
    roots = set()
    if pid is not None:
        roots.add(pid)
    if identity is not None:
        flag = re.compile(r"(?:^|\s)-id=" + re.escape(identity) + r"(?=\s|$)")
        roots.update(current for current, info in table.items() if flag.search(info.command))
    elif orphaned and pid is None:
        roots.update(current for current, info in table.items() if info.parent == 1)
    roots -= excluded
    if all_processes and pid is None and identity is None and not orphaned:
        return sorted(table.keys() - excluded)
    return sorted(current for current in table.keys() - excluded if ancestors(table, current) & roots)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-id")
    parser.add_argument("-pid", type=int)
    parser.add_argument("-ppid1", action="store_true")
    parser.add_argument("-allps", action="store_true")
    parser.add_argument("-9", dest="force", action="store_true")
    parser.add_argument("-info", action="store_true")
    parser.add_argument("-dryrun", action="store_true")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    if (args.pid is not None and args.pid < 2) or not (args.id or args.pid or args.ppid1 or args.allps):
        parser.error("choose a task, a positive process ID above 1, orphaned processes or all user processes")
    if args.allps and (args.id or args.pid or args.ppid1):
        parser.error("-allps requires its own invocation")
    try:
        location = None
        if args.id:
            group, task, unit = task_identity(args.id)
            scratch = ClassicConfig(args.config).work_directory(socket.gethostname())
            location = Path(scratch) / f"{unit.replace('/', '.')}.{group}_t{task}"
        table = processes()
        victims = selected(table, args.id, args.pid, args.ppid1, args.allps)
        sig = signal.SIGKILL if args.force else signal.SIGTERM
        if (args.info or args.dryrun) and victims:
            print(f"kill -{sig.name.removeprefix('SIG')} " + " ".join(map(str, victims)), flush=True)
        if not args.dryrun and victims:
            current = processes()
            for pid in victims:
                if current.get(pid) == table[pid]:
                    try:
                        os.kill(pid, sig)
                    except ProcessLookupError:
                        pass
        if location:
            if args.info or args.dryrun:
                print(f"unlink {location}", flush=True)
            if not args.dryrun and location.is_symlink():
                location.unlink(missing_ok=True)
    except (OSError, ParseError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Classic dTM process cleanup failed: {error}\n")


if __name__ == "__main__":
    main()
