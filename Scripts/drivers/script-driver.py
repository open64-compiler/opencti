#!/usr/bin/env python3
"""Run a Classic script test unit with Python only."""

import argparse
import os
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HOME))

from cti.classic_driver import run_script_driver


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-unit", required=True)
    args = parser.parse_args(argv)
    try:
        return run_script_driver(args.unit, dict(os.environ))
    except Exception as exc:
        sys.stderr.write(f"script-driver.py: {exc}\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
