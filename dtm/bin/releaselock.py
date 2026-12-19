#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Release a performance-host lock through the Classic Java dTM scheduler."""

import argparse
import os
from pathlib import Path
import sys
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import dtm_reservation_client as managed
from dtm_classic import ClassicConfig, exchange, machine_name, user


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machine")
    parser.add_argument("--config", type=Path)
    managed.options(parser)
    args = parser.parse_args()
    if args.operation and args.dtm_port is None:
        parser.error("--operation requires the managed port")
    try:
        if args.dtm_port is not None:
            return managed.release(args, machine_name(args.machine))
        owner = user()
        if os.environ.get("DTM_GROUP_ID") and os.environ.get("DTM_TASK_ID"):
            owner = os.environ.get("TM_INVOKER", owner)
        reply = exchange(ClassicConfig(args.config).endpoint(), "RELEASELOCK", machine_name(args.machine), owner)
        print(reply)
        return 0 if reply.startswith("Machine released:") else 1
    except (OSError, ParseError, ValueError) as error:
        parser.exit(1, f"dTM releaselock failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
