#!/usr/bin/env python3
"""Run the CUDA/h20 OpenCTI unit through the H20 reservation gateway."""
import argparse
import io
import json
import posixpath
import shlex
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

FILES = ("run_h20_gemm.sh", "gemm_driver.cu", "selected.cu")
MAKE_WRAPPER = Path(__file__).resolve().with_name("Makefile.CTI")
TERMINAL = {"completed", "failed", "cancelled", "timed_out"}


def remote(host, command, payload=None):
    return subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "--", host, command],
        input=payload, stdout=subprocess.PIPE, check=True, timeout=60,
    ).stdout


def request(cli, host, body):
    proc = subprocess.run(
        [cli, "--host", host, "request"], input=json.dumps(body).encode(),
        stdout=subprocess.PIPE, check=True, timeout=70,
    )
    reply = json.loads(proc.stdout)
    if not reply["ok"]:
        raise RuntimeError(f"Gateway rejected {body['operation']}: {reply['error']}")
    return reply["reservation"]


def stage(host, src, work):
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        archive.add(MAKE_WRAPPER, arcname=MAKE_WRAPPER.name, recursive=False)
        for name in FILES:
            archive.add(src / name, arcname=name, recursive=False)
    root = shlex.quote(work)
    remote(host, f"umask 077; mkdir -- {root} && tar -xf - -C {root}"
           f" && chmod u+x -- {root}/run_h20_gemm.sh", payload.getvalue())


def collect(host, snapshot, work, results):
    failed = False
    logs = snapshot.get("logs") or {}
    for local_name, path in (
        ("stdout.log", logs.get("stdout")), ("stderr.log", logs.get("stderr")),
        ("compare.results", f"{work}/compare.results"),
    ):
        if not path or posixpath.dirname(path) != work:
            failed = True
            continue
        try:
            content = remote(host, f"cat -- {shlex.quote(path)}")
            (results / local_name).write_bytes(content)
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"Could not collect {local_name}: {exc}", file=sys.stderr)
            failed = True
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--groups", type=Path, help="Local CTI_GROUPS root")
    mode.add_argument("--resume", type=Path, help="Local attempt directory to resume")
    parser.add_argument("--host", required=True, help="SSH destination for the H20 submit host")
    parser.add_argument("--profile", default="h20-pilot")
    parser.add_argument("--staging", help="Approved absolute staging root on the H20 host")
    parser.add_argument("--node", help="Slurm node name for the preflight check")
    parser.add_argument("--nvcc", default="/usr/local/cuda/bin/nvcc")
    parser.add_argument("--unit", default="CUDA/h20", choices=["CUDA/h20"])
    parser.add_argument("--results", type=Path, default=Path.home() / "opencti-h20-results")
    args = parser.parse_args()
    cli = str(Path(__file__).resolve().parents[2] / "tools" / "cti-gpu")
    host = args.host

    if args.resume:
        results = args.resume.resolve()
        body = json.loads((results / "request.json").read_text())
        reservation_id = str(uuid.UUID(body["reservation_id"], version=None))
        work = body["job"]["work_dir"]
        if (not posixpath.isabs(work) or posixpath.basename(work) != f"gemm-{reservation_id}"
                or body["job"]["argv"] != [f"{work}/launch.sh"]):
            raise ValueError("Saved request does not describe an H20 GEMM attempt.")
    else:
        if not args.node or not args.staging or not posixpath.isabs(args.staging):
            parser.error("--node and an absolute --staging path are required for a new attempt")
        if not posixpath.isabs(args.nvcc):
            parser.error("--nvcc must be an absolute path")
        unit = args.groups / args.unit
        src = unit / "Src"
        for file in [unit / "tmconfig", *(src / name for name in FILES)]:
            if not file.is_file() or file.is_symlink():
                raise ValueError(f"Expected a regular test file: {file}")
        # Exclusive Slurm allocations do not fence off existing direct GPU use.
        node = shlex.quote(args.node)
        nvcc = shlex.quote(args.nvcc)
        remote(host, f'set -eu; test "$(sinfo -h -n {node} -o %T)" = idle || '
               '{ echo "Slurm node is not idle." >&2; exit 1; }; '
               'processes=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader); '
               'test -z "$processes" || { echo "GPU compute processes are active." >&2; exit 1; }; '
               f'test -x {nvcc}; command -v make >/dev/null')
        reservation_id = str(uuid.uuid4())
        work = posixpath.join(posixpath.normpath(args.staging), f"gemm-{reservation_id}")
        results = (args.results / reservation_id).resolve()
        results.mkdir(parents=True, mode=0o700)
        body = {
            "schema": "opencti.reservation-request/v1",
            "operation": "submit",
            "profile": args.profile,
            "reservation_id": reservation_id,
            "job": {
                "work_dir": work,
                "argv": [f"{work}/launch.sh"],
                "time_minutes": 5,
            },
        }
        # The gateway requires argv[0] to be a staged executable.
        stage(host, src, work)
        launcher = f"#!/bin/sh\nexport NVCC={nvcc}\nexec ./run_h20_gemm.sh\n".encode()
        target = shlex.quote(f"{work}/launch.sh")
        remote(host, f"umask 077; cat > {target} && chmod u+x -- {target}", launcher)
        (results / "request.json").write_text(json.dumps(body, indent=2) + "\n")

    print(f"Reservation {reservation_id}\nResults: {results}", flush=True)
    try:
        snapshot = request(cli, host, body)
        get = {key: body[key] for key in ("schema", "profile", "reservation_id")}
        get["operation"] = "get"
        deadline = time.monotonic() + 15 * 60
        previous = None
        while True:
            status = (snapshot["state"], snapshot["allocation"],
                      (snapshot.get("slurm") or {}).get("job_id"))
            if status != previous:
                print(f"State: {status[0]}, allocation: {status[1]}, Slurm job: {status[2] or 'pending'}",
                      flush=True)
                previous = status
            if status[0] in TERMINAL and status[1] == "released":
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Wait expired before Slurm confirmed allocation release.")
            time.sleep(5)
            snapshot = request(cli, host, get)
        (results / "reservation.json").write_text(json.dumps(snapshot, indent=2) + "\n")
        collected = collect(host, snapshot, work, results)
        if collected and snapshot["state"] == "completed" and (results / "compare.results").stat().st_size == 0:
            print((results / "stdout.log").read_text(errors="replace"), end="")
            print("PASS: GEMM validated and Slurm released the node.")
            return 0
        print(f"FAIL: inspect the reservation and collected logs in {results}", file=sys.stderr)
        return 1
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"{exc}\nResume with {shlex.quote(sys.argv[0])} --host {shlex.quote(host)} --resume {shlex.quote(str(results))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
