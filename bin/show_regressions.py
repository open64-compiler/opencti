#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare Classic failure caches for two schedules on the same day."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from classic_operator import DAYS, read_input


def cache_path(schedule, day):
    data = read_input("--operator-schedule", schedule)
    home = Path(data["home"])
    directory = Path(data["cache_dir"]) if data["cache_dir"] else home / "data" / (schedule.name + "..cache_dir")
    return home, directory / f"errors.{day}.cache"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-between", "--between", required=True, type=Path)
    parser.add_argument("-and", "--and", dest="other", required=True, type=Path)
    parser.add_argument("-day", "--day", required=True, choices=DAYS)
    parser.add_argument("-refresh", "--refresh", action="store_true")
    args = parser.parse_args()
    try:
        sources = (args.between, args.other)
        files = [cache_path(source, args.day) for source in sources]
        if args.refresh:
            for _, path in files:
                path.unlink(missing_ok=True)
            for source, (home, _) in zip(sources, files):
                subprocess.run([os.environ.get("CTI_PERL") or "perl", str(home / "bin/www/update_cache.pl"),
                                "-day", args.day, "-sched", str(source.absolute())],
                               stdout=subprocess.PIPE, check=True)
        for _, path in files:
            if not path.is_file():
                parser.exit(1, f"Couldn't find file {path}\n")
        reference, candidate = [read_input("--operator-cache", path) for _, path in files]
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")

    by_basename = {Path(key).name: reference[key] for key in sorted(reference) if key != "TIME_STAMP"}
    print(f"List of regressions between {args.between} and {args.other}:")
    regressions = []
    for key in sorted(candidate):
        if key != "TIME_STAMP":
            name = Path(key).name
            regressions.extend(f"{name}: {test}" for test in sorted(candidate[key])
                               if test != "STATUS" and not by_basename.get(name, {}).get(test))
    print("\n".join(regressions) if regressions else "No regressions found.")


if __name__ == "__main__":
    main()
