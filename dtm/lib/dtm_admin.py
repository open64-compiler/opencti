# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Classic Java dTM pool and queue administration."""

import argparse
import base64
import hmac
import os
import secrets
import time
from pathlib import Path
import pwd
import re
import socket
import subprocess
from xml.etree.ElementTree import ParseError

from dtm_classic import ClassicConfig, clean_info, exchange, machine_name, running, start_server, user, wait_server


SIMPLE = {
    "setlaunch": "SETLAUNCH",
    "createpool": "CREATEPOOL",
    "deletepool": "DELETEPOOL",
}


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group()
    for name in ("start", "stop", "verify", "status", "dynamic", "perfstatus"):
        commands.add_argument("-" + name, "--" + name, action="store_true")
    for name in ("cancel", "inactivate", "disable", "enable", "resched", "debug", "addmachine",
                 "rmmachine", "detachmachine", "perfcancel", "pool_status", *SIMPLE):
        commands.add_argument("-" + name, "--" + name)
    commands.add_argument("-machine_status", "-ms", "--machine-status")
    for name in ("pool", "sameas", "frompool", "info", "user"):
        parser.add_argument("-" + name, "--" + name)
    parser.add_argument("-file", "--file", type=Path)
    parser.add_argument("-server", "--server", nargs="?", const="")
    parser.add_argument("-bg", "--bg", action="store_true")
    parser.add_argument("--config", type=Path)
    return parser, parser.parse_args(argv)


def task_range(value):
    match = re.fullmatch(r"([0-9]+):(.+)", value)
    if match is None:
        raise ValueError("Expected GROUP:TASK or GROUP:TASK..TASK.")
    group, entries = match.groups()
    tasks = []
    for entry in entries.split(","):
        start, delimiter, stop = entry.partition("..")
        first, last = int(start), int(stop) if delimiter else int(start)
        if first < -1 or last < first or last - first > 10000:
            raise ValueError("Invalid or excessive Classic task range.")
        tasks.extend(range(first, last + 1))
        if len(tasks) > 10000:
            raise ValueError("A cancellation may name at most 10,000 tasks.")
    return group, tasks


def descriptor(config, value, sameas, frompool):
    if sameas and frompool:
        raise ValueError("Choose either -sameas or -frompool.")
    if sameas or frompool:
        return f"{machine_name(value)}:{'sameas' if sameas else 'frompool'}:{sameas or frompool}"
    host, *values = value.split(":")
    machine_name(host)
    if len(values) == 2 and values[0] in {"sameas", "frompool"}:
        return value
    if not values:
        configured = next((item for item in config.tree.findall("machine") if item.findtext("host") == host), None)
        if configured is not None:
            values = [configured.findtext(name, "") for name in ("os", "arch", "impl", "freq", "cpus", "workdir")]
            values.extend(item.text for item in configured.findall("service") if item.text)
    defaults = ("", "", "", "-1", "-1", config.setting("defworkdir", "/tmp/dTM"))
    common = [supplied or default for supplied, default in zip([*values, *[""] * 6], defaults)]
    services = values[6:] or [item.text for item in config.server.findall("defservice") if item.text]
    return ":".join([host, *common, *services])


def main(argv):
    parser, args = options(argv)
    try:
        config = ClassicConfig(args.config)
        if args.server == "":
            print(config.setting("host"))
            return 0
        endpoint = config.endpoint(args.server, args.bg)
        username = user()

        def send(command, *values, **options):
            return exchange(endpoint, command, *values, **options)

        def mutate(command, *values):
            key = Path(os.environ["DTM_ADMIN_KEY_FILE"]).read_bytes()
            if len(key) < 32:
                raise ValueError("A Classic signing key requires at least 32 bytes")
            fields = [command, *values, str(int(time.time())), secrets.token_hex(16)]
            signature = hmac.digest(key, "%".join(fields).encode(), "sha256")
            reply = send(*fields, base64.b64encode(signature).decode())
            expected = {"ENABLE": "ENABLED", "DISABLE": "DISABLED"}.get(command, "PASS")
            if reply.partition("%")[0] != expected:
                raise ValueError(reply or "No acknowledgement")
            return reply

        if args.pool and not (args.addmachine or args.detachmachine):
            raise ValueError("For one membership use -detachmachine HOST -pool POOL. -rmmachine is global.")
        if args.detachmachine and not args.pool:
            raise ValueError("-detachmachine requires -pool")
        if args.verify:
            return subprocess.run([*config.java(), "dTMConfig", str(config.path)]).returncode
        if args.start:
            start_server(config, endpoint)
            print(f"dTM server is up on {endpoint[0]}:{endpoint[1]}")
        elif args.stop:
            reply = send("STOPSERVER", first_line=True)
            print(reply)
            if "already a background server" not in reply:
                wait_server(endpoint, False)
        elif args.status:
            if not running(endpoint):
                raise ValueError(f"The dTM server is unavailable on {endpoint[0]}:{endpoint[1]}.")
            print(f"dTM server is UP on {endpoint[0]}:{endpoint[1]}")
        elif args.cancel:
            if re.match(r"^[0-9]+:", args.cancel):
                group, tasks = task_range(args.cancel)
                for task in tasks:
                    print(send("KILL", username, group, task))
            else:
                pwd.getpwnam(args.cancel)
                reply = send("DUMPUSERSTATE", args.cancel)
                for job in reply.split("%")[2:]:
                    group = job.partition("^")[0]
                    if group.isdecimal():
                        print(send("KILL", username, group, -1))
        elif args.resched or args.inactivate:
            group, tasks = task_range(args.resched or args.inactivate)
            if len(tasks) != 1 or tasks[0] < 1:
                raise ValueError("Specify one positive task ID.")
            if args.inactivate:
                print(send("INACTIVE", socket.gethostname(), group, tasks[0])
                      or f"Task {group}:{tasks[0]} is inactivated.")
            else:
                print(send("RESCHED", group, tasks[0]))
        elif args.enable or args.disable or args.addmachine or args.rmmachine or args.detachmachine:
            if args.disable and not args.info:
                raise ValueError("-info is required when disabling a host.")
            names = args.enable or args.disable or args.addmachine or args.rmmachine or args.detachmachine
            failed = False
            for item in names.split(","):
                try:
                    if args.addmachine:
                        reply = mutate("ADDMACHINE", username, args.pool or "Default",
                                       descriptor(config, item, args.sameas, args.frompool))
                    else:
                        host = machine_name(item)
                        if args.disable:
                            info = f"{args.user} {args.info}" if args.user else args.info
                            reply = mutate("DISABLE", host, username, clean_info(info))
                        elif args.enable:
                            reply = mutate("ENABLE", host, username)
                        elif args.detachmachine:
                            reply = mutate("DETACHMACHINE", username, host, args.pool)
                        else:
                            reply = mutate("REMOVEMACHINE", username, host)
                    print(item.partition(":")[0], reply)
                except (ValueError, OSError) as error:
                    print(item.partition(":")[0], "failed", error)
                    failed = True
            return int(failed)
        elif args.pool_status:
            for pool in args.pool_status.split(","):
                reply = send("DUMPPOOLSTATE", pool)
                if not reply.startswith("CURPOOLSTATE%"):
                    raise ValueError(reply or "No pool status returned.")
                for host in reply.split("%")[3:]:
                    print(":".join([pool, *host.split(":")[:5]]))
        elif args.machine_status:
            hosts = set(args.machine_status.split(","))
            for item in send("DUMPMACHINELIST").split("%"):
                if item.partition(":")[0] in hosts:
                    print(item)
        elif args.dynamic:
            if args.file:
                data = args.file.read_text().splitlines()[0].rstrip("\0")
            else:
                data = send("DYNAMACHSTATE").partition("%")[2]
            print("Machine Avail Status Error CPU Idle% DU% SW% LastFailTime User/Info/DisableTime")
            for item in data.split("#"):
                fields = item.split(":")
                if len(fields) >= 9:
                    print(" ".join(fields[:9]), "/".join(fields[9:]))
        elif args.perfstatus:
            print(send("PERFSTATUS", "idlePerfScheduler"))
        elif args.perfcancel:
            print(send("PERFKILL", username, args.perfcancel))
        elif args.debug:
            component, sep, value = args.debug.partition(":")
            if not sep or component not in {"level", "scheduler", "connection"}:
                raise ValueError("Expected level:N, scheduler:on/off, or connection:on/off.")
            print(send("DEBUG", component, value))
        else:
            for name, command in SIMPLE.items():
                if value := getattr(args, name):
                    print(mutate(command, username, value))
                    break
            else:
                parser.error("specify a Classic dTM command")
    except (OSError, ValueError, KeyError, IndexError, ParseError) as error:
        parser.exit(1, f"Classic dTM command failed: {error}\n")
    return 0
