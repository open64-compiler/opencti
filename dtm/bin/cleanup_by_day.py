#!/usr/bin/env python3
"""Preview or prune expired Java dTM runs in an OpenCTI results store."""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cti.api import APIError
from cti.dtm_provider import TARGET
from cti.records import SHA256
from cti.retention import Retention
from cti.store import Store


def keep_ids(path):
    if path is None:
        return ()
    identifiers = [word for line in path.read_text(encoding="utf-8").splitlines()
                   for word in line.partition("#")[0].split()]
    if any(not SHA256.fullmatch(identifier) for identifier in identifiers):
        raise ValueError("The keep file must contain OpenCTI run IDs.")
    return identifiers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path, help="primary results store directory")
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument("--days", "-days", type=int, help="retain this many days (default 30)")
    schedule.add_argument("--before", help="exclusive local calendar cutoff in YYYY-MM-DD")
    parser.add_argument("--keep", "-keep", type=Path, help="file of run IDs to retain")
    parser.add_argument("--apply", metavar="PREVIEW_ID", help="apply a previously generated preview with the same cutoff")
    args = parser.parse_args()
    if args.days is not None and args.days < 1:
        parser.error("--days must be positive")
    if args.apply and not args.before:
        parser.error("use --before with the cutoff printed by the preview when applying")
    try:
        days = args.days if args.days is not None else 30
        before = args.before or (date.today() - timedelta(days=days)).isoformat()
        retention = Retention(Store(args.state_dir), target=TARGET, keep_runs=keep_ids(args.keep))
        body = {"before": before}
        if args.apply:
            result = retention.apply({**body, "preview_id": args.apply})
        else:
            result = retention.preview(body)
    except (APIError, OSError, OverflowError, ValueError) as error:
        parser.exit(1, f"dTM history cleanup failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
