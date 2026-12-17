#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the availability of a Classic loadd worker."""

import argparse
import re
import socket
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--machine", "-machine", "-m", required=True)
    parser.add_argument("--port", "-port", "-p", type=int, default=5010)
    args = parser.parse_args()
    if not 1024 < args.port < 65535:
        parser.error("port must be between 1025 and 65534")
    try:
        with socket.create_connection((args.machine, args.port), timeout=1) as connection:
            response = bytearray()
            while b"&" not in response and len(response) < 1024:
                chunk = connection.recv(1024 - len(response))
                if not chunk:
                    break
                response.extend(chunk)
        if not response:
            raise ValueError(f"{args.machine} reply empty???")
        values = response.partition(b"&")[0].decode("ascii").split(":")
        if len(values) != 3 or any(not re.fullmatch(r"[+-]?\d+", value.strip()) for value in values):
            raise ValueError(f"{args.machine} replied unrecognized format")
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1

    idle, disk, swap = map(int, values)
    if idle > 2 and disk < 95 and swap < 90:
        print(f"{args.machine} available with\n        cpu idle: {values[0]}\n"
              f"        disk use: {values[1]}\n        swap use: {values[2]}")
        return 0
    print(f"{args.machine} not available with")
    for over_limit, label, value in ((disk > 95, "disk use", values[1]),
                                     (swap > 90, "swap use", values[2]),
                                     (idle < 2, "cpu idle", values[0])):
        if over_limit:
            print(f"{label}: {value}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
