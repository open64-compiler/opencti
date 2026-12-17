#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check or select a Classic dTM worker using TCP loadd measurements."""

import argparse
import random
import re
import socket
import sys
import time


LOAD_PORT = 5010
PROBE_SECONDS = 1
LOAD_LIMIT = 1024
METRICS = ("cpu idle", "disk use", "swap use")


def read_load(machine, port):
    with socket.create_connection((machine, port), timeout=PROBE_SECONDS) as connection:
        deadline = time.monotonic() + PROBE_SECONDS
        response = bytearray()
        while b"&" not in response and len(response) < LOAD_LIMIT:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{machine} did not send complete loadd measurements")
            connection.settimeout(remaining)
            chunk = connection.recv(LOAD_LIMIT - len(response))
            if not chunk:
                break
            response.extend(chunk)
    if not response:
        raise ValueError(f"{machine} replied without loadd measurements")
    stats = response.partition(b"&")[0]
    if not re.fullmatch(rb"[0-9]{1,3}:[0-9]{1,3}:[0-9]{1,3}", stats):
        raise ValueError(f"{machine} replied with unrecognized loadd measurements")
    values = tuple(map(int, stats.split(b":")))
    if any(value > 100 for value in values):
        # loadd sends 999 for a failed disk measurement.
        raise ValueError(f"{machine} replied with unavailable loadd measurements")
    return values


def availability(load):
    idle, disk, swap = load
    return idle > 2 and disk < 95 and swap < 90


def select_worker(candidates, port):
    remaining = list(dict.fromkeys(host for arg in candidates if (host := arg.strip())))
    random.shuffle(remaining)
    busy = None
    for machine in remaining:
        try:
            load = read_load(machine, port)
        except (OSError, ValueError):
            continue
        if availability(load):
            return machine
        if busy is None:
            busy = machine
    return busy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--machine", "-machine", "-m", help="test one worker, returning 0 for available, 1 for busy, or 255 for a probe error")
    mode.add_argument("--select-workers", action="store_true", help="print a worker from the candidate list, preferring available workers")
    parser.add_argument("--port", "-port", "-p", type=int, default=LOAD_PORT)
    parser.add_argument("candidates", nargs="*", metavar="HOST")
    args = parser.parse_args()
    if not 1024 < args.port < 65535:
        parser.error("port must be between 1025 and 65534")
    if args.select_workers:
        machine = select_worker(args.candidates, args.port)
        print(machine or "ALLDOWN!")
        return 0 if machine else 1
    if args.candidates or not args.machine.strip():
        parser.error("--machine expects one worker name")

    try:
        load = read_load(args.machine, args.port)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 255

    if availability(load):
        print(f"{args.machine} available with")
        for label, value in zip(METRICS, load):
            print(f"        {label}: {value}")
        return 0
    print(f"{args.machine} not available with")
    idle, disk, swap = load
    for over_limit, label, value in ((disk > 95, "disk use", disk),
                                     (swap > 90, "swap use", swap),
                                     (idle < 2, "cpu idle", idle)):
        if over_limit:
            print(f"{label}: {value}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
