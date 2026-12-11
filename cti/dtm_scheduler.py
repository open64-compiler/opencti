"""Run the local Java dTM scheduler and relay a private, file-based job protocol."""

import argparse
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from . import dtm_pilot as pilot
from .dtm_files import agrees, read, write
from .records import SHA256

INSTALL = Path("/opt/opencti-dtm")
PORT = 6969


def configuration(directory, spool, slots):
    template = (INSTALL / "dtm/conf/dTM_conf.xml").read_text().split("\n<dTM>", 1)[0]
    path = directory / "dtm.xml"
    path.write_text(template + f"""
<dTM>
  <server>
    <dtmhome>{INSTALL}/dtm</dtmhome>
    <host>127.0.0.1</host>
    <port>{PORT}</port><auxport>{PORT + 1}</auxport>
    <rsh>/bin/false</rsh><loadmonitor>/bin/false</loadmonitor>
    <loadmonport>{PORT + 2}</loadmonport><loadmontimeout>10</loadmontimeout>
    <sysinfo>/bin/false</sysinfo><admin>{pilot.USER}</admin><webaccount>{pilot.USER}</webaccount>
    <defworkdir>{spool}</defworkdir><defservice>native</defservice>
    <log>{directory}/scheduler.log</log><errorlog>{directory}/scheduler.err</errorlog>
    <launchgroupcount>1</launchgroupcount><launchgroupwait>10</launchgroupwait>
  </server>
  <machine>
    <host>127.0.0.1</host><os>Linux</os><arch>aarch64</arch>
    <cpus>{slots}</cpus><service>native</service>
  </machine>
  <pool><name>Default</name><host>127.0.0.1</host></pool>
  <user><name>{pilot.USER}</name><mpool>Default</mpool><priority>2</priority></user>
</dTM>
""")
    return path


def ready():
    with pilot.scheduler(PORT) as stream:
        pilot.send(stream, "DUMPPOOLSTATE", "Default")
        return stream.readline(16384).startswith(b"CURPOOLSTATE%")


def observe(directory, spool, generation):
    pilot.private_directory(directory)
    ticket = pilot.ticket_id(directory.name.removeprefix("job-"))
    request = read(directory / "request.json")
    if set(request) != {"run_id"} or not SHA256.fullmatch(request["run_id"]):
        raise ValueError("Expected a retained native run ID")
    previous_file = directory / "status.json"
    previous = read(previous_file) if previous_file.exists() else {}
    cancel = (directory / "cancel").is_file()
    done = directory / "done.json"
    if previous.get("state") in {"done", "cancelled", "error"}:
        return
    claim_file = directory / "claim.json"
    claim = read(claim_file) if claim_file.is_file() else {}
    original_generation = claim.get("generation", previous.get("generation", generation))
    if done.is_file():
        if read(done) != request:
            raise ValueError("Native completion does not match the requested run")
        state = "done"
    elif original_generation != generation:
        state = "unknown"
    elif cancel and not previous:
        state = "cancelled"
    else:
        agrees(claim_file, {"generation": generation, **request})
        work = pilot.workspace(spool, ticket)
        if not claim:
            receipt = pilot.submit(spool, PORT, ticket, "pass")
        elif (work / "request.json").is_file():
            receipt = pilot.status(work)
        else:
            # There was a crash or disconnect during OPENGRP. Do not send it twice.
            receipt = {"state": "submission_uncertain"}
        if cancel and receipt["state"] in {"queued", "running"}:
            receipt = pilot.cancel(work, PORT)
        state = receipt["state"]
        task = receipt.get("task")
        if state == "queued" and (directory / "assigned").is_file():
            state = "assigned"
        if state == "submission_uncertain":
            state = "unknown"
        previous = {**previous, "task": task}

    value = {**request, "generation": original_generation, "state": state}
    if previous.get("task"):
        value["task"] = previous["task"]
    if state == "unknown":
        value["message"] = "Java dTM could not confirm this ticket. Keep its evidence and review the scheduler before retrying."
    if value != previous:
        write(previous_file, value)


def bridge_worker(spool, work, task):
    directory = spool.parent / work.name
    pilot.private_directory(directory)
    pilot.private_directory(work)
    if work != pilot.workspace(spool, directory.name.removeprefix("job-")) or pilot.status(work)["task"] != task:
        raise ValueError("dTM task identity does not match its durable request")
    request = read(directory / "request.json")
    print(f"PID {os.getpid()}", flush=True)
    agrees(directory / "assigned", {"task": task, **request})
    while True:
        path = directory / "done.json"
        if path.exists():
            if read(path) != request:
                raise ValueError("dTM completion belongs to another run")
            print("%%RTN%% 0", flush=True)
            return
        time.sleep(.2)


def serve(root, slots):
    if platform.system() != "Linux" or platform.machine() != "aarch64":
        raise ValueError("The Java dTM provider requires a Linux ARM64 scheduler")
    pilot.private_directory(root)
    spool = root / "spool"
    spool.mkdir(mode=0o700, exist_ok=True)
    pilot.private_directory(spool)
    generation = uuid4().hex
    heartbeat = root / "scheduler.json"
    with pilot.lock(root / ".scheduler.lock"), tempfile.TemporaryDirectory(prefix="opencti-dtm-") as work:
        scratch = Path(work)
        config = configuration(scratch, spool, slots)
        server = subprocess.Popen(["java", "-cp", str(INSTALL / "classes"), "dTMServer",
                                   f"-config={config}", f"-native-pilot-root={spool}"], cwd=scratch)
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    if ready():
                        break
                except OSError:
                    pass
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Java dTM did not start")
                time.sleep(.1)
            next_heartbeat = 0
            while server.poll() is None:
                now = time.monotonic()
                if now >= next_heartbeat:
                    if not ready():
                        raise RuntimeError("Java dTM stopped responding")
                    write(heartbeat, {"generation": generation, "slots": slots})
                    next_heartbeat = now + 2
                requests = [path for path in root.glob("job-*/request.json")
                            if re.fullmatch(r"job-[a-f0-9]{32}", path.parent.name)]
                for request in sorted(requests, key=lambda path: (path.stat().st_mtime_ns, path.parent.name)):
                    try:
                        observe(request.parent, spool, generation)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        print(f"dTM observation {request.parent.name}: {exc}", file=sys.stderr, flush=True)
                time.sleep(.2)
            raise RuntimeError(f"Java dTM exited with status {server.returncode}")
        finally:
            heartbeat.unlink(missing_ok=True)
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("serve")
    run.add_argument("--root", type=Path, default=Path("/bridge"))
    run.add_argument("--slots", type=int, choices=range(1, 5), default=2)
    worker = sub.add_parser("worker")
    worker.add_argument("spool", type=Path)
    worker.add_argument("work", type=Path)
    worker.add_argument("task")
    args = parser.parse_args()

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        if args.command == "serve":
            serve(args.root, args.slots)
        else:
            bridge_worker(args.spool, args.work, args.task)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
