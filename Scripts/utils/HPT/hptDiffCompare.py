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
"""Compare HPT output against its primary master and alternate masters."""

import os
from pathlib import Path
import re
import subprocess
import sys


def error(message):
    print(f"hptDiffCompare.pl: {message}", file=sys.stderr)
    print("CompareInternalError")
    return 1


def compare(current, master, report):
    with open(report, "wb") as stream:
        try:
            status = subprocess.run(
                ["diff", "--", current, master], stdout=stream, stderr=subprocess.STDOUT, check=False,
            ).returncode
        except OSError as exc:
            stream.write(f"diff: {exc.strerror}\n".encode())
            return False
        return status == 0


def main(argv):
    arguments = argv[:4]
    if len(arguments) != 4 or any(value in ("", "0") for value in arguments):
        return error("invalid parameter")
    _, current, master, tag = arguments
    if not os.path.isfile(current):
        return error(f"can't access file {current}")
    tools = os.environ.get("CTI_TOOLDIR")
    if not tools or not os.path.isdir(tools):
        return error("environment variable CTI_TOOLDIR not set or set to non-directory")

    report = current + ".diff"
    try:
        if compare(current, master, report):
            return 0
        # The stock wrapper searches beside the target of a staged master link.
        # Walk the same pattern in directory order so the final attempted diff
        # stays available for triage when nothing matches.
        source = Path(master)
        if source.is_symlink():
            source = source.resolve()
        folder = source.parent
        if not folder.is_dir():
            return error(f"can't change directory to {folder}")
        try:
            pattern = re.compile("^" + source.name + ".+")
        except re.error:
            return error(f"invalid alternate master pattern for {source.name}")
        with os.scandir(folder.resolve()) as entries:
            for entry in entries:
                if pattern.match(entry.name) and compare(current, entry.path, report):
                    return 0
    except (OSError, RuntimeError) as exc:
        return error(str(exc))
    print(tag)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
