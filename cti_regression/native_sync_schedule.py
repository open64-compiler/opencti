"""Prepare a native daily schedule for the qualified SYNC add-and-fetch cases."""

import json
from pathlib import Path

from cti.adoption import capture_git_inputs
from cti.snapshots import Entry, pack

from cti_regression.native_schedule import packet_for, prepare, schedule_cli

ROOT = Path(__file__).resolve().parents[1]
REVISION = "2204d66a9d537af16d6cbb494db25e6d2eae48ad"
UNIT = "Regression/sync"
CASES = tuple("__sync_add_and_fetch" + suffix for suffix in ("", "_1", "_2", "_4", "_8"))
NAME = "regression-sync-add-fetch-gcc"
RELEASE_PACKET = "cti_regression/sync-add-fetch-inputs.tar"


def git_packet(checkout, *, cases=CASES):
    """Snapshot the tracked compile-only configuration and qualified C inputs."""
    return compile_packet(checkout, UNIT, cases, (f"cti_groups/{UNIT}/tmconfig",))


def compile_packet(checkout, unit, cases, configurations):
    paths = ["cti_groups/Regression/tmconfig", *configurations]
    paths.extend(f"cti_groups/{unit}/Src/{case}.c" for case in cases)
    names = " ".join(f"{case}.c" for case in cases)
    options = f"""export SELECTIONS={unit}
export TESTS="{names}"
export DATA_MODE=
export DATA_MODE_CHECK=false
export OPT_LEVEL=2
export CC=/usr/bin/gcc
export CT_CHECK_EXIT=true
""".encode()
    registration = {
        "schema": "opencti.regression-suite/v1",
        "unit": unit,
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
