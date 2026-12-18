#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Run the Classic DiffCcLdMsg comparator."""

import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    from hptDiffCompare import main

    raise SystemExit(main([*sys.argv[1:], "DiffCcLdMsg"]))
