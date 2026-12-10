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


def main(argv):
    operations = {"single-line": single_line, "count-tests": count_tests}
    if len(argv) != 2 or argv[0] not in operations:
        return 2
    try:
        result = operations[argv[0]](Path(argv[1]))
    except (OSError, ValueError):
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
