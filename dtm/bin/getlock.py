#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Request a performance-host lock from the configured Classic Java dTM scheduler."""

import argparse
import os
from pathlib import Path
import re
import socket
import sys
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import dtm_reservation_client as managed
from dtm_classic import ClassicConfig, clean_info, exchange, machine_name, user


def requested_machines(value):
    path = Path(value)
    if "," not in value and path.is_file():
        text = " ".join(line.partition("#")[0] for line in path.read_text().splitlines())
    else:
        text = value
    result = [machine_name(item) for item in re.split(r"[,\s]+", text.strip()) if item]
    if not result:
        raise ValueError("Specify at least one performance host.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machines", help="comma-separated hostnames or a file containing hostnames")
    parser.add_argument("-locktime", "--locktime", type=int, default=0)
    parser.add_argument("-waittime", "--waittime", type=int, default=0)
    parser.add_argument("-priority", "--priority", type=int)
    parser.add_argument("-info", "--info", required=True)
    parser.add_argument("-reserve", "--reserve", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--keep-after-return", action="store_true",
                        help="keep a managed CPU task reservation after verified worker return")
    managed.options(parser)
    args = parser.parse_args()
    if args.keep_after_return and args.dtm_port is None:
        parser.error("--keep-after-return requires the managed port")
    if args.operation and args.dtm_port is None:
        parser.error("--operation requires the managed port")
    try:
        machines = requested_machines(args.machines)
        lock = args.locktime or int(os.environ.get("DTM_PERF_LOCKTIME", "0"))
        wait = args.waittime or int(os.environ.get("DTM_PERF_WAITTIME", "0"))
        if lock < 1 or wait < 0 or (args.priority is not None and args.priority < 0):
            raise ValueError("Lock time must be positive. Wait time and priority must be nonnegative.")
        if args.dtm_port is not None:
            return managed.acquire(args, machines, lock, wait)
        if args.priority is None:
            args.priority = 2
        config = ClassicConfig(args.config)
        group = os.environ.get("DTM_GROUP_ID")
        task = os.environ.get("DTM_TASK_ID")
        local_task = os.environ.get("CTI_TASK_ID")
        info = clean_info(args.info)
        endpoint = config.endpoint()
        if group and task:
            fields = ("dTM", ",".join(machines), lock, wait, group, task, info)
        else:
            host = socket.gethostname()
            view = os.environ.get("CLEARCASE_ROOT")
            interactive = args.reserve and not (local_task or os.environ.get("REAL_HARDWARE_MACHINE"))
            fields = ("User" if interactive else "Rerun", ",".join(machines), lock, wait, args.priority,
                      host, user(), info, Path(view).name if view else host)
        reply = exchange(endpoint, "GETLOCK", *fields, timeout=wait * 60 + 30 if wait else None,
                         connect_retries=5 if task or local_task else 0)
        if fields[0] == "User" and reply == "PASS":
            print(f"Your getlock request has been accepted by dTM server on {endpoint[0]}.")
            print("You will receive an email when a performance machine is allocated.")
        elif reply in machines:
            print(reply)
        else:
            raise ValueError(reply or "The scheduler returned no lock.")
    except (OSError, ParseError, ValueError) as error:
        parser.exit(1, f"dTM getlock failed: {error}\n")


if __name__ == "__main__":
    main()
