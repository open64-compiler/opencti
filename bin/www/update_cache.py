#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Refresh a Classic schedule cache with the Python data reader."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from lib.classic_exports import cache_main

if __name__ == "__main__":
    raise SystemExit(cache_main(ROOT))
