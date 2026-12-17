#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
exec python3 -B -c '
import runpy
import sys
from pathlib import Path

launcher = Path(sys.argv.pop(1)).resolve()
runpy.run_path(str(launcher.with_name("CTItmpclean.py")), run_name="__main__")
' "$0" "$@"
