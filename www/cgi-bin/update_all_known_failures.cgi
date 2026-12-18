#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from lib.classic_failure_cgi import main

if __name__ == "__main__":
    main(ROOT, "update_all_known_failures")
