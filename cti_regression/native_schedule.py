"""Prepare a private daily schedule for a packaged regression campaign."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cti.api import APIError
from cti.native_catalog import resolve_plan
from cti.schedule import HOUR_MINUTE, SCHEMA, WEEKDAYS
from cti.store import Store


def packet_for(root, release_packet, git_packet):
    if (root / "cti/release-tests.json").is_file():
        # The verified release includes the Git-derived packet.
        return (root / release_packet).read_bytes()
    return git_packet(root)


def prepare(store, image, zone, at, *, name, tests, packet):
    if not HOUR_MINUTE.fullmatch(at):
        raise ValueError("Use HH:MM for the local schedule time")
    ZoneInfo(zone)
    plan = resolve_plan(store, packet(), image, native_only=True)
    if {test["id"] for test in plan["tests"]} != set(tests):
        raise ValueError("The pinned plan did not resolve the qualified case list")
    return {"schema": SCHEMA, "timezone": zone,
            "schedules": [{"name": name, "plan": plan["id"], "weekdays": list(WEEKDAYS), "at": at}]}


def schedule_cli(description, prepare_schedule, *, campaigns=()):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--state-dir", type=Path, required=True, help="existing OpenCTI result store")
    parser.add_argument("--image", required=True, help="pinned Linux ARM64 GCC worker image ID")
    parser.add_argument("--timezone", required=True)
    parser.add_argument("--at", required=True, help="local time in HH:MM")
    parser.add_argument("--config", type=Path, required=True, help="new private schedule JSON path")
    if campaigns:
        parser.add_argument("--campaign", choices=campaigns, required=True, help="select a qualified packaged campaign")
    args = parser.parse_args()
    try:
        if args.config.exists() or args.config.is_symlink():
            raise FileExistsError(f"Schedule already exists: {args.config}")
        selection = {"campaign": args.campaign} if campaigns else {}
        config = prepare_schedule(Store(args.state_dir), args.image, args.timezone, args.at, **selection)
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
