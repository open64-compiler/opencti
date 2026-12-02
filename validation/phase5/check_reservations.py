#!/usr/bin/env python3
"""Qualify the live Slurm lifecycle with short, inventory-only H20 jobs."""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.store import atomic_write, canonical
from tools.cti_reservation.cli import ssh_request
from tools.cti_reservation.protocol import REQUEST


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--staging", type=PurePosixPath, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker-restart-only", action="store_true", help="Crash and replace an isolated per-test worker")
    args = parser.parse_args()
    if not args.staging.is_absolute() or ".." in args.staging.parts:
        parser.error("Use the canonical absolute staging root for the profile.")
    args.output.mkdir(mode=0o700)
    root = args.staging / ("phase5-lifecycle-" + str(uuid.uuid4()))
    submitted, requests, units = {}, {}, []
    journal = root / "isolated-journal"

    def ssh(command, stdin=None):
        return subprocess.run(
            ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "--", args.host, command],
            input=stdin if stdin is not None else b"", stdout=subprocess.PIPE,
            check=True, timeout=30,
        ).stdout

    def request(case, operation):
        body = requests[case].copy()
        if operation != "submit":
            body.update(operation=operation)
            body.pop("job")
        if args.worker_restart_only:
            answer = json.loads(ssh(shlex.join(["cti-gpu", "--state-dir", str(journal), "gateway"]), canonical(body)))
        else:
            answer = ssh_request(args.host, body)
        if not answer["ok"]:
            raise RuntimeError(str(answer["error"]))
        result = answer["reservation"]
        atomic_write(args.output / f"{case}.json", canonical(result))
        return result

    def wait(case, states, seconds=80):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            result = request(case, "get")
            if result["state"] in states:
                print(case, result["state"], result["allocation"], (result.get("slurm") or {}).get("job_id"), flush=True)
                return result
            if result["allocation"] == "released":
                raise RuntimeError(f"{case} released in unexpected state {result['state']}")
            time.sleep(3)
        raise RuntimeError(f"Timed out observing {case}: {states}")

    ssh('set -eu; test "$(sinfo -h -n ' + shlex.quote(args.node) + ' -o %T)" = idle; '
        'test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"')
    source = (ROOT / "validation/h20-pilot/inspect-gpus.py").read_bytes()
    cases = (("A", 3, 150),) if args.worker_restart_only else (
        ("A", 3, 150), ("B", 2, 0), ("C", 1, 100), ("D", 2, 0),
    )
    for case, minutes, hold in cases:
        work = root / case
        entry = work / "inspect-gpus.py"
        ssh("umask 077; mkdir -p -- " + shlex.quote(str(work)) + " && cat > " +
            shlex.quote(str(entry)) + " && chmod u+x -- " + shlex.quote(str(entry)), source)
        requests[case] = {"schema": REQUEST, "operation": "submit", "profile": args.profile,
                          "reservation_id": str(uuid.uuid4()),
                          "job": {"work_dir": str(work), "argv": [str(entry), "--hold-seconds", str(hold)],
                                  "time_minutes": minutes}}
    atomic_write(args.output / "requests.json", canonical(requests))

    def submit(case):
        submitted[case] = True
        return request(case, "submit")

    def start_worker():
        unit = f"opencti-phase5-{uuid.uuid4().hex}.service"
        units.append(unit)
        ssh(shlex.join(["systemd-run", "--user", "--collect", "--unit=" + unit,
                        "/usr/local/bin/cti-gpu", "--state-dir", str(journal), "worker", "--interval", "2"]))
        return unit

    try:
        unit = start_worker() if args.worker_restart_only else None
        submit("A")
        first = wait("A", {"running"})
        if unit:
            job = first["slurm"]["job_id"]
            if not job.isdecimal():
                raise RuntimeError("Unexpected Slurm job identity")
            ssh(shlex.join(["systemctl", "--user", "kill", "--signal=SIGKILL", unit]))
            observed = ssh(shlex.join(["squeue", "-h", "-j", job, "-o", "%T"])).strip()
            if observed != b"RUNNING":
                raise RuntimeError("the Slurm job did not survive isolated worker loss")
            start_worker()
            resumed = request("A", "submit")
            if resumed["slurm"]["job_id"] != job:
                raise RuntimeError("replacement worker did not reconcile the original Slurm job")
            request("A", "cancel")
            terminal = wait("A", {"cancelled"})
            if terminal["allocation"] != "released":
                raise RuntimeError("the original allocation was not released")
            atomic_write(args.output / "receipt.json", canonical({
                "schema": "opencti.phase5-worker-recovery/v1", "initial": first,
                "slurm_survived_worker_loss": True, "resumed": resumed, "terminal": terminal,
            }))
            return
        submit("B")
        queued = wait("B", {"queued"})
        reason = queued["slurm"]["reason"]
        if not reason or not any(word in reason for word in ("Resources", "ReqNodeNotAvail", "Nodes_busy")):
            raise RuntimeError(f"Queued for an unexpected reason: {reason}")
        replayed = request("B", "submit")
        if replayed["slurm"]["job_id"] != queued["slurm"]["job_id"]:
            raise RuntimeError("Repeat submission changed the bound Slurm job")
        for case, evidence in (("A-running", first), ("B-queued", queued), ("B-resubmitted", replayed)):
            atomic_write(args.output / (case + ".json"), canonical(evidence))
        job = first["slurm"]["job_id"]
        if not job.isdecimal():
            raise RuntimeError("Unexpected Slurm job identity")
        (args.output / "slurm-allocation.txt").write_bytes(ssh("scontrol show job " + job))
        request("A", "cancel")
        cancelled = wait("A", {"cancelled"})
        second = wait("B", {"completed"})
        submit("C")
        expired = wait("C", {"timed_out"}, seconds=155)
        submit("D")
        recovery = wait("D", {"completed"})
        for case, snapshot in zip("ABCD", (cancelled, second, expired, recovery)):
            if snapshot["allocation"] != "released":
                raise RuntimeError(f"{case} allocation was not released")
            if snapshot["logs"]:
                for label, log in snapshot["logs"].items():
                    (args.output / f"{case}.{label}").write_bytes(ssh("cat -- " + shlex.quote(log)))
        atomic_write(args.output / "receipt.json", canonical({
            "schema": "opencti.phase5-slurm-lifecycle/v1", "queue_reason": reason,
            "same_job_after_reconnect": True, "terminal": dict(zip("ABCD", (cancelled, second, expired, recovery))),
        }))
    except BaseException:
        for case in submitted:
            try:
                request(case, "cancel")
            except Exception as exc:
                print(f"Could not request cancellation for {case}: {exc}", file=sys.stderr)
        raise
    finally:
        for unit in units:
            ssh(shlex.join(["systemctl", "--user", "stop", unit]) + " 2>/dev/null || true")


if __name__ == "__main__":
    main()
