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

"""Compare Classic output using whitespace-insensitive diff."""

import os
import stat
import subprocess
import sys
import tempfile


def invalid(message):
    # The wrappers surface this prefix in existing regression logs.
    print(f"diffCompare.pl: {message}", file=sys.stderr)
    return 1


def report_mode(path):
    try:
        metadata = os.lstat(path)
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISREG(metadata.st_mode):
            return stat.S_IMODE(metadata.st_mode) & 0o777
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def compare(current, master):
    destination = current + ".diff"
    mode = report_mode(destination)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=os.path.dirname(destination) or ".",
                                         prefix=".cti-diff.", delete=False) as report:
            staging = report.name
            try:
                status = subprocess.run(
                    ["diff", "-w", "--", current, master], stdout=report,
                    stderr=subprocess.STDOUT, check=False,
                ).returncode
            except OSError as exc:
                status = 2
                report.write(f"diff: {exc.strerror}\n".encode())
            os.fchmod(report.fileno(), mode)
        os.replace(staging, destination)
        staging = None
        return status
    finally:
        if staging is not None:
            os.unlink(staging)


def main(argv):
    arguments = argv[:4]
    if len(arguments) != 4 or any(value in ("", "0") for value in arguments):
        return invalid("invalid parameter")
    _, current, master, tag = arguments
    if not os.path.isfile(current):
        return invalid(f"can't access file {current}")
    if not os.access(master, os.R_OK) or (not os.path.isfile(master) and os.path.realpath(master) != os.devnull):
        return invalid(f"can't access master file {master}")

    try:
        result = compare(current, master)
    except OSError as exc:
        return invalid(str(exc))
    if result == 1:
        print(tag)
    elif result != 0:
        return invalid(f"diff failed (status {result}). See {current}.diff")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
