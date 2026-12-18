#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Signal a selected process tree, with an optional dry run."""
import argparse
from collections import defaultdict
import os
import signal
import subprocess
import sys


def snapshot():
    table = {}
    for line in subprocess.check_output(["ps", "-e", "-o", "pid=,ppid=,pgid=,lstart="], text=True).splitlines():
        pid, parent, group, started = line.split(None, 3)
        if sys.platform.startswith("linux"):
            try:
                with open(f"/proc/{pid}/stat") as record:
                    started = record.read().rsplit(")", 1)[1].split()[19]
            except (OSError, IndexError):
                continue
        table[int(pid)] = (int(parent), int(group), started)
    return table


def descendants(table, root):
    children = defaultdict(list)
    for pid, (parent, _, _) in table.items():
        children[parent].append(pid)
    pending, seen = [root], set()
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        pending.extend(children[pid])
    return {pid: table[pid] for pid in seen if pid in table and pid > 1}


def deliver(targets, number, *, groups=False, preview=False, verbose=False):
    current = snapshot()
    valid = {pid: current[pid] for pid, info in targets.items()
             if pid in current and current[pid][2] == info[2]}
    victims = sorted({info[1] for info in valid.values()} if groups else valid)
    own = os.getpgrp() if groups else os.getpid()
    victims = [pid for pid in victims if pid > 1 and pid != own] + ([own] if own in victims else [])
    if preview or verbose:
        values = " ".join(map(str, victims))
        print(f"killtree: kill {-number if groups else number} {values}", file=sys.stderr)
    if not preview:
        send = os.killpg if groups else os.kill
        for victim in victims:
            try:
                send(victim, number)
            except ProcessLookupError:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", action="store_true")
    parser.add_argument("-v", action="store_true")
    parser.add_argument("-g", action="store_true")
    parser.add_argument("signal", type=int)
    parser.add_argument("pid", type=int)
    args = parser.parse_args()
    if args.pid <= 1 or args.signal <= 0 or args.signal not in signal.valid_signals():
        parser.error("specify a positive target PID above 1 and a valid signal")
    table = snapshot()
    if args.v:
        for pid, (parent, group, _) in sorted(table.items()):
            print(f"{pid:5d} ppid: {parent} pgid: {group}", file=sys.stderr)
    try:
        deliver(descendants(table, args.pid), args.signal, groups=args.g, preview=args.n, verbose=args.v)
    except OSError as error:
        parser.exit(1, f"killtree: {error}\n")


if __name__ == "__main__":
    main()
