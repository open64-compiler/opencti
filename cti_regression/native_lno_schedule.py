"""Prepare a native daily schedule for the qualified Regression/lno cases."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cti.adoption import capture_git_inputs
from cti.api import APIError
from cti.native_catalog import resolve_plan
from cti.schedule import HOUR_MINUTE, SCHEMA, WEEKDAYS
from cti.snapshots import Entry, pack
from cti.store import Store

ROOT = Path(__file__).resolve().parents[1]
REVISION = "2204d66a9d537af16d6cbb494db25e6d2eae48ad"
UNIT = "Regression/lno"
CASES = ("bug15841", "bug16160")
NAME = "regression-lno-gcc"
RELEASE_PACKET = "cti_regression/lno-inputs.tar"


def git_packet(checkout):
    """Keep the test source, per-case options and masters pinned in Git."""
    paths = ["cti_groups/Regression/tmconfig"] + [
        f"cti_groups/{UNIT}/{folder}/{case}.{extension}"
        for case in CASES
        for folder, extension in (("Src", "c"), ("Src", "tmconfig"), ("Masters", "out"))
    ]
    names = " ".join(f"{case}.c" for case in CASES)
    options = f"""export SELECTIONS={UNIT}
export TESTS="{names}"
export DATA_MODE=
export DATA_MODE_CHECK=false
export OPT_LEVEL=2
export CC=/usr/bin/gcc
export CC_OPTIONS="-include stdio.h"
export MASTER_FILE_PATH="../Masters"
export RUN_TESTS_CHECK_EXIT=true
export RUN_TESTS_PAD_OUTPUT=true
""".encode()
    registration = {
        "schema": "opencti.regression-suite/v1",
        "unit": UNIT,
        "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
        "cases": {f"{case}.c": {"allow_overrides": False} for case in CASES},
    }
    return pack(capture_git_inputs(checkout, REVISION, paths, {
        "run.opt": Entry(0o644, options),
        "regression-suite.json": Entry(0o644, json.dumps(registration).encode()),
    }))


def native_packet():
    if (ROOT / "cti/release-tests.json").is_file():
        # The verified release includes the Git-derived packet and needs no source checkout.
        return (ROOT / RELEASE_PACKET).read_bytes()
    return git_packet(ROOT)


def prepare_schedule(store, image, zone, at):
    if not HOUR_MINUTE.fullmatch(at):
        raise ValueError("Use HH:MM for the local schedule time")
    ZoneInfo(zone)
    plan = resolve_plan(store, native_packet(), image, native_only=True)
    if {test["id"] for test in plan["tests"]} != {f"{UNIT}/{case}.c" for case in CASES}:
        raise ValueError("The pinned plan did not resolve the qualified case list")
    return {"schema": SCHEMA, "timezone": zone,
            "schedules": [{"name": NAME, "plan": plan["id"], "weekdays": list(WEEKDAYS), "at": at}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True, help="existing OpenCTI result store")
    parser.add_argument("--image", required=True, help="pinned Linux ARM64 GCC worker image ID")
    parser.add_argument("--timezone", required=True)
    parser.add_argument("--at", required=True, help="local time in HH:MM")
    parser.add_argument("--config", type=Path, required=True, help="new private schedule JSON path")
    args = parser.parse_args()
    try:
        if args.config.exists() or args.config.is_symlink():
            raise FileExistsError(f"Schedule already exists: {args.config}")
        config = prepare_schedule(Store(args.state_dir), args.image, args.timezone, args.at)
        data = json.dumps(config, indent=2) + "\n"
        # Publish without overwriting a parallel operator's schedule review.
        temporary = args.config.with_name(f".{args.config.name}.{uuid4().hex}.tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as file:
                file.write(data)
            os.link(temporary, args.config)
        finally:
            temporary.unlink()
    except (APIError, OSError, ValueError, ZoneInfoNotFoundError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
