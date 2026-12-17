#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Show the first start and last finish across Classic logs for each day."""

import argparse
from glob import glob
from pathlib import Path
import re
import subprocess
import sys
from time import ctime

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from classic_operator import DAYS, read_input

TIMING = re.compile(r"TIME_TAKEN.*\[(\d+) - (\d+)\]")


def timing(path):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = TIMING.search(line)
                if match:
                    finish, start = map(int, match.groups())
                    return start, finish
    except FileNotFoundError:
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-s", required=True, help="comma-separated schedule paths or glob patterns")
    parser.add_argument("-day", "--day", default=",".join(DAYS), help="comma-separated days")
    args = parser.parse_args()
    schedules = args.s.split(",")
    days = args.day.lower().split(",")
    print("Elapsed times for CTI testing")
    print(f"  Schedule files checked: {' '.join(schedules)} for {' '.join(days)}\n")
    try:
        templates = []
        for schedule in schedules:
            paths = sorted(glob(schedule))
            if not paths:
                parser.exit(1, f"Schedule file: {schedule} not found, please re-specify\n")
            for path in paths:
                templates.extend(row["LOGNAME"] for row in read_input("--operator-schedule", Path(path))["rows"])
        for day in days:
            intervals = [value for template in templates if template
                         if (value := timing(Path(template.replace("DAY", day, 1)))) is not None]
            if intervals:
                start = min(value[0] for value in intervals)
                finish = max(value[1] for value in intervals)
                minutes, seconds = divmod(finish - start, 60)
                hours, minutes = divmod(minutes, 60)
                print(f"Elapsed time: {hours:02d}:{minutes:02d}:{seconds:02d} ({ctime(start)} to {ctime(finish)})\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
