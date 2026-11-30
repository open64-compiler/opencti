#!/usr/bin/env python3
"""Record allocation evidence and hold an H20 reservation for a pilot check."""

import argparse
import csv
from datetime import datetime, timezone
import io
import json
import os
import re
import socket
import subprocess
import sys
import time


def record(event, **fields):
    print(json.dumps({"event": event, "utc": datetime.now(timezone.utc).isoformat(), **fields}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hold-seconds", type=int, default=0, help="seconds to keep the allocation after inventory")
    args = parser.parse_args()
    if args.hold_seconds < 0:
        parser.error("--hold-seconds must be nonnegative")

    job_id = os.environ.get("SLURM_JOB_ID")
    if not job_id:
        sys.exit("Run this pilot inside a Slurm allocation")

    record(
        "allocation_started",
        host=socket.gethostname(),
        job_id=job_id,
        node_list=os.environ.get("SLURM_JOB_NODELIST"),
        job_gpus=os.environ.get("SLURM_JOB_GPUS"),
        cuda_visible_devices=os.environ.get("CUDA_VISIBLE_DEVICES"),
    )
    output = subprocess.check_output([
        "nvidia-smi", "--query-gpu=name,uuid,pci.bus_id,driver_version",
        "--format=csv,noheader",
    ], text=True, timeout=15)
    gpus = [
        {"name": name, "uuid": uuid, "pci_bus_id": bus, "driver": driver}
        for name, uuid, bus, driver in csv.reader(io.StringIO(output), skipinitialspace=True)
    ]
    record("gpu_inventory", gpus=gpus)
    if len(gpus) != 8 or len({gpu["uuid"] for gpu in gpus}) != 8:
        sys.exit("Expected eight distinct physical GPU UUIDs")
    if any(not re.search(r"\bH20\b", gpu["name"], re.IGNORECASE) for gpu in gpus):
        sys.exit("Expected NVIDIA H20 GPUs")

    deadline = time.monotonic() + args.hold_seconds
    while time.monotonic() < deadline:
        record("waiting", job_id=job_id)
        time.sleep(min(10, max(0, deadline - time.monotonic())))
    record("completed", job_id=job_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
