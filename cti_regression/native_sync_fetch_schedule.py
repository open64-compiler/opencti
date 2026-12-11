"""Prepare a native daily schedule for the qualified SYNC fetch-and-add cases."""

from cti_regression import native_sync_schedule
from cti_regression.native_schedule import packet_for, prepare, schedule_cli

ROOT = native_sync_schedule.ROOT
REVISION = native_sync_schedule.REVISION
UNIT = native_sync_schedule.UNIT
CASES = tuple("__sync_fetch_and_add" + suffix for suffix in ("", "_1", "_2", "_4", "_8"))
NAME = "regression-sync-fetch-add-gcc"
RELEASE_PACKET = "cti_regression/sync-fetch-add-inputs.tar"


def git_packet(checkout):
    return native_sync_schedule.git_packet(checkout, cases=CASES)


def native_packet():
    return packet_for(ROOT, RELEASE_PACKET, git_packet)


def prepare_schedule(store, image, zone, at):
    return prepare(store, image, zone, at, name=NAME, tests=[f"{UNIT}/{case}.c" for case in CASES],
                   packet=native_packet)


if __name__ == "__main__":
    schedule_cli(__doc__, prepare_schedule)
