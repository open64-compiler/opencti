#!/usr/bin/env python3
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

"""Compare regression output and emit the legacy result tag when diff fails."""

import os
import subprocess
import sys


def invalid(message):
    # The wrappers surface this prefix in existing regression logs.
    print(f"diffCompare.pl: {message}", file=sys.stderr)
    return 1


def main(argv):
    arguments = argv[:4]
    if len(arguments) != 4 or any(value in ("", "0") for value in arguments):
        return invalid("invalid parameter")
    _, current, master, tag = arguments
    if not os.path.isfile(current):
        return invalid(f"can't access file {current}")
    if not os.access(master, os.R_OK):
        return invalid(f"can't access master file {master}")

    try:
        with open(current + ".diff", "wb") as report:
            try:
                result = subprocess.run(
                    ["diff", "-w", "--", current, master],
                    stdout=report, stderr=subprocess.STDOUT, check=False,
                ).returncode
            except OSError as exc:
                report.write(f"diff: {exc.strerror}\n".encode())
                result = 2
    except OSError as exc:
        print(f"diffCompare.pl: {exc}", file=sys.stderr)
        result = 2
    if result:
        print(tag)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
