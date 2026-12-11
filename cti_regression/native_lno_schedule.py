"""Prepare a native daily schedule for the qualified Regression/lno cases."""

import json
from pathlib import Path

from cti.adoption import capture_git_inputs
from cti.snapshots import Entry, pack

from cti_regression.native_schedule import packet_for, prepare, schedule_cli

ROOT = Path(__file__).resolve().parents[1]
REVISION = "2204d66a9d537af16d6cbb494db25e6d2eae48ad"
UNIT = "Regression/lno"
CASES = ("bug15841", "bug16160")
NAME = "regression-lno-gcc"
RELEASE_PACKET = "cti_regression/lno-inputs.tar"


def git_packet(checkout, *, cases=CASES):
    """Keep the test source, per-case options and masters pinned in Git."""
    paths = ["cti_groups/Regression/tmconfig"] + [
        f"cti_groups/{UNIT}/{folder}/{case}.{extension}"
        for case in cases
        for folder, extension in (("Src", "c"), ("Src", "tmconfig"), ("Masters", "out"))
    ]
    names = " ".join(f"{case}.c" for case in cases)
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
        "cases": {f"{case}.c": {"allow_overrides": False} for case in cases},
    }
    return pack(capture_git_inputs(checkout, REVISION, paths, {
        "run.opt": Entry(0o644, options),
        "regression-suite.json": Entry(0o644, json.dumps(registration).encode()),
    }))


def native_packet():
    return packet_for(ROOT, RELEASE_PACKET, git_packet)


def prepare_schedule(store, image, zone, at):
    return prepare(store, image, zone, at, name=NAME, tests=[f"{UNIT}/{case}.c" for case in CASES],
                   packet=native_packet)


def main():
    schedule_cli(__doc__, prepare_schedule)


if __name__ == "__main__":
    main()
