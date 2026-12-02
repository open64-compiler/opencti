#!/usr/bin/env python3
"""Run CTI test units through the H20 reservation gateway."""
import argparse
import io
import json
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

from h20_report import write_report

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


def stage(host, src, work, entry):
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        for path in sorted(src.rglob("*")):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError(f"Expected a regular source file or directory: {path}")
            relative = path.relative_to(src).as_posix()
            if relative == "launch.sh":
                raise ValueError(f"launch.sh is reserved by the H20 runner: {path}")
            if path.name == "compare.results":
                continue
            if entry == "run_h20_gemm.sh" and relative in {"Makefile.CTI", "gemm_driver"}:
                continue
            archive.add(path, arcname=relative, recursive=False)
        if entry == "run_h20_gemm.sh":
            archive.add(MAKE_WRAPPER, arcname=MAKE_WRAPPER.name, recursive=False)
    root = shlex.quote(work)
    remote(host, f"umask 077; mkdir -- {root} && tar -xf - -C {root}"
           f" && chmod u+x -- {shlex.quote(f'{work}/{entry}')}", payload.getvalue())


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


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def prepare(args, groups, unit_name, results_root):
    host = args.host
    unit = (groups / unit_name).resolve()
    if groups not in unit.parents:
        raise ValueError(f"Unit must be inside CTI_GROUPS: {unit_name}")
    src = unit / "Src"
    if not (unit / "tmconfig").is_file() or not src.is_dir() or src.is_symlink():
        raise ValueError(f"Expected a CTI unit with tmconfig and Src/: {unit}")
    entry = "run-cti-test.sh"
    if unit_name == "CUDA/h20" and not (src / entry).exists():
        entry = "run_h20_gemm.sh"
    if not (src / entry).is_file() or (src / entry).is_symlink():
        raise ValueError(f"Expected a regular test launcher: {src / entry}")
    cases = args.case or []
    if cases and (entry != "run-cti-test.sh" or any(
        not re.fullmatch(r"[A-Za-z0-9_-]+", case) or not (src / "tests" / case / "case.mk").is_file()
        for case in cases
    )):
        raise ValueError(f"Unknown selected case in {unit_name}")

    # Direct GPU work on the host may be invisible to Slurm.
    remote(host, f'set -eu; test "$(sinfo -h -n {shlex.quote(args.node)} -o %T)" = idle || '
           '{ echo "Slurm node is not idle." >&2; exit 1; }; '
           'processes=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader); '
           'test -z "$processes" || { echo "GPU compute processes are active." >&2; exit 1; }')
    reservation_id = str(uuid.uuid4())
    work = posixpath.join(posixpath.normpath(args.staging), f"cti-{reservation_id}")
    results = results_root / reservation_id
    results.mkdir(parents=True, mode=0o700)
    save_json(results / "attempt.json", {"unit": unit_name, **({"cases": cases} if cases else {})})
    body = {
        "schema": "opencti.reservation-request/v1",
        "operation": "submit",
        "profile": args.profile,
        "reservation_id": reservation_id,
        "job": {"work_dir": work, "argv": [f"{work}/launch.sh"], "time_minutes": 5},
    }
    stage(host, src, work, entry)
    command = shlex.join([f"./{entry}", *cases])
    launcher = f"#!/bin/sh\nexport NVCC={shlex.quote(args.nvcc)}\nexec {command}\n"
    target = shlex.quote(f"{work}/launch.sh")
    remote(host, f"umask 077; cat > {target} && chmod u+x -- {target}", launcher.encode())
    save_json(results / "request.json", body)
    return results, body


def resume(results):
    body = json.loads((results / "request.json").read_text())
    reservation_id = str(uuid.UUID(body["reservation_id"]))
    work = body["job"]["work_dir"]
    if (not posixpath.isabs(work)
            or posixpath.basename(work) not in {f"{prefix}-{reservation_id}" for prefix in ("gemm", "cti")}
            or body["job"]["argv"] != [f"{work}/launch.sh"]):
        raise ValueError("Saved request does not describe an H20 test attempt.")
    return body


def run_attempt(cli, host, results, body):
    reservation_id = body["reservation_id"]
    work = body["job"]["work_dir"]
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
        save_json(results / "reservation.json", snapshot)
        collected = collect(host, snapshot, work, results)
        if collected and snapshot["state"] == "completed" and (results / "compare.results").stat().st_size == 0:
            print((results / "stdout.log").read_text(errors="replace"), end="")
            print("PASS: CTI validation succeeded and Slurm released the node.")
            return 0
        print(f"FAIL: inspect the reservation and collected logs in {results}", file=sys.stderr)
        return 1
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"{exc}\nResume with {shlex.quote(sys.argv[0])} --host {shlex.quote(host)} --resume {shlex.quote(str(results))}", file=sys.stderr)
        return 2


def main():
    cli = str(Path(__file__).resolve().parents[2] / "tools" / "cti-gpu")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--groups", type=Path, help="Local CTI_GROUPS root")
    mode.add_argument("--resume", type=Path, help="Local attempt directory to resume")
    mode.add_argument("--report-only", action="store_true", help="Regenerate the local results page")
    parser.add_argument("--host", help="SSH destination for the submit host")
    parser.add_argument("--profile", default="h20-pilot")
    parser.add_argument("--staging", help="Approved absolute staging root")
    parser.add_argument("--node", help="Slurm node name for the preflight check")
    parser.add_argument("--nvcc", default="/usr/local/cuda/bin/nvcc")
    parser.add_argument("--unit", action="append", help="CTI unit relative to CTI_GROUPS (repeatable)")
    parser.add_argument("--case", action="append", help="Run only a named case in each selected unit")
    parser.add_argument("--results", type=Path, default=Path.home() / "opencti-h20-results")
    parser.add_argument("--usage", action="store_true", help="Refresh H20 usage over SSH")
    parser.add_argument("--partition", default="h20", help="Slurm partition for the usage snapshot")
    parser.add_argument("--open", action="store_true", help="Open the results page in a browser")
    args = parser.parse_args()
    if args.case and not args.groups:
        parser.error("--case requires --groups")
    if (not args.report_only or args.usage) and not args.host:
        parser.error("--host is required for submissions, resumes, and usage refreshes")
    if args.groups:
        if not args.node or not args.staging or not posixpath.isabs(args.staging):
            parser.error("--node and an absolute --staging path are required for a new attempt")
        if not posixpath.isabs(args.nvcc):
            parser.error("--nvcc must be an absolute path")
    results_root = args.results.expanduser().resolve()
    status = 0
    if args.resume:
        results = args.resume.expanduser().resolve()
        results_root = results.parent
        status = run_attempt(cli, args.host, results, resume(results))
    elif args.groups:
        groups = args.groups.expanduser().resolve()
        units = list(dict.fromkeys(args.unit or ["CUDA/h20"]))
        for unit in units:
            print(f"Unit: {unit}", flush=True)
            try:
                results, body = prepare(args, groups, unit, results_root)
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
                print(f"Could not stage {unit}: {exc}", file=sys.stderr)
                status = 2
                break
            attempt_status = run_attempt(cli, args.host, results, body)
            status = max(status, attempt_status)
            if attempt_status == 2:
                break
    if args.usage:
        try:
            collector = Path(__file__).with_name("h20_usage.py")
            snapshot = json.loads(remote(args.host, f"python3 - {shlex.quote(args.partition)}",
                                         collector.read_bytes()))
            results_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            save_json(results_root / "h20-usage.json", snapshot)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Could not refresh H20 usage: {exc}", file=sys.stderr)
            status = max(status, 2)
    path = write_report(results_root)
    print(f"Results page: {path}")
    if args.open:
        import webbrowser
        webbrowser.open(path.as_uri())
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
