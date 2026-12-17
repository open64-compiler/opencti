#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Report current worker information in the Classic dTM load monitor format."""

import argparse
from datetime import datetime, timedelta
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess


def key_values(path):
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return {}
    return {key.strip(): value.strip() for line in reversed(lines)
            for key, separator, value in [line.partition(":")] if separator}


def node_file(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def sysctl(name):
    try:
        return subprocess.check_output(["sysctl", "-n", name], text=True, stderr=subprocess.DEVNULL,
                                       timeout=3).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def megahertz(cpu):
    try:
        return float(cpu.get("cpu MHz", "0"))
    except ValueError:
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=Path.cwd())
    args = parser.parse_args()
    machine = platform.uname()
    address = "Unknown"
    try:
        address = socket.gethostbyname(machine.node)
    except OSError:
        pass
    model, processor = machine.machine, machine.processor or machine.machine
    memory, speed, uptime = 0, 0, "Unknown"
    flavor = machine.system
    if machine.system == "Linux":
        info = key_values("/proc/cpuinfo")
        processor = info.get("model name") or info.get("Hardware") or processor
        model = node_file("/sys/devices/virtual/dmi/id/product_name") or model
        memory = int((key_values("/proc/meminfo").get("MemTotal", "").split() or ["0"])[0]) * 1024
        speed = megahertz(info) / 1000
        clock = node_file("/proc/uptime").split()
        if clock:
            uptime = str(timedelta(seconds=int(float(clock[0]))))
        try:
            flavor = platform.freedesktop_os_release().get("PRETTY_NAME", flavor)
        except (AttributeError, OSError):
            pass
    elif machine.system == "Darwin":
        flavor = f"macOS {platform.mac_ver()[0]}".strip()
        model = sysctl("hw.model") or model
        processor = sysctl("machdep.cpu.brand_string") or processor
        memory = int(sysctl("hw.memsize") or 0)
        speed = int(sysctl("hw.cpufrequency") or 0) / 1_000_000_000
    disk = shutil.disk_usage(args.work_dir)
    values = {
        "Nodename": machine.node, "IP Address": address, "Release": machine.release, "Flavor": flavor,
        "Machine model": model, "Memory": f"{memory / (1024 ** 3):.2f} GB",
        "Number of Cores": os.cpu_count() or 0, "Clock speed": f"{speed:.2f} GHz",
        "Processor model": processor, "Disk info": f"{disk.free // (1024 ** 2)} MiB free",
        "Uptime": uptime, "TZ": datetime.now().astimezone().tzname() or "Unknown",
    }
    for key, value in values.items():
        print(f"{key:<16}= {value}")


if __name__ == "__main__":
    main()
