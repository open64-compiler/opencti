# ====================================================================
#
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# All Rights Reserved.
#
# Open64 is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# Open64 is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.
#
# ====================================================================
"""Byte-oriented file operations used by the stock Test Manager."""

import os
from pathlib import Path
import re
import sys


def single_line(path):
    with path.open("rb") as stream:
        return b" ".join((line[:-1] if line.endswith(b"\n") else line) for line in stream
                         if not re.match(rb"^\s+$|^\s*#", line))


def count_tests(workdir):
    files = list((workdir / "TMmsgs").glob("enumfile.*"))
    if not files or any(not path.is_file() for path in files):
        # Keep the stock diagnostic for a missing or unusable enumeration.
        raise ValueError("No usable enumeration files")
    count = 0
    for path in files:
        with path.open("rb") as stream:
            count += sum(block.count(b"\n") for block in iter(lambda: stream.read(64 * 1024), b""))
    return str(count).encode("ascii")


COMPLETED_TASK = re.compile(rb"Task Completed\([0-9]+, [0-9]+, [0-9]+, ([0-9]+)\) [0-9]+:[0-9]+:(\S+) on \S+$")


def sort_units(log, units):
    # Keep the Classic 10000-second sentinel and its historical index
    # calculation, including the lower-than-median choice for odd samples.
    elapsed = {unit: [10000] for unit in units}
    try:
        with log.open("rb") as stream:
            for line in stream:
                match = COMPLETED_TASK.search(line)
                if match and match[2] in elapsed:
                    elapsed[match[2]].append(int(match[1]))
    except FileNotFoundError:
        # A new installation may have no timing history yet.
        pass
    scores = {}
    for unit, times in elapsed.items():
        times.sort()
        scores[unit] = times[max(0, len(times) // 2 - 1)]
    # Classic hash order varied on ties. Keep the input selection order.
    return b"\n".join(sorted(elapsed, key=scores.__getitem__, reverse=True))


def main(argv):
    operations = {"single-line": single_line, "count-tests": count_tests}
    try:
        if len(argv) >= 2 and argv[0] == "sort-units":
            result = sort_units(Path(argv[1]), list(map(os.fsencode, argv[2:])))
        elif len(argv) == 2 and argv[0] in operations:
            result = operations[argv[0]](Path(argv[1]))
        else:
            return 2
    except (OSError, ValueError):
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
