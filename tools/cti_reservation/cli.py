"""Manual CLI, JSON gateway, and worker entry points."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

from .protocol import MAX_REQUEST_BYTES, REQUEST, RESPONSE, RequestError, error_response, validate_request
from .service import Service


def read_request():
    payload = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    if len(payload) > MAX_REQUEST_BYTES:
        raise RequestError("invalid_request", "request exceeds 64 KiB")
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise RequestError("invalid_request", "expected one UTF-8 JSON request") from exc


def ssh_request(host, request):
    result = subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "--", host, "cti-gpu gateway"],
        input=json.dumps(request).encode(), stdout=subprocess.PIPE, timeout=60,
    )
    if result.returncode:
        raise RuntimeError(f"SSH gateway exited with status {result.returncode}; outcome unknown")
    try:
        reply = json.loads(result.stdout)
    except (ValueError, RecursionError) as exc:
        raise RuntimeError("SSH gateway returned invalid JSON; outcome unknown") from exc
    if not isinstance(reply, dict) or reply.get("schema") != RESPONSE or type(reply.get("ok")) is not bool:
        raise RuntimeError("SSH gateway returned an invalid reservation response; outcome unknown")
    if reply["ok"] and reply.get("operation") != request["operation"]:
        raise RuntimeError("SSH gateway returned an unexpected operation; outcome unknown")
    return reply


def local_request(config, state_dir, request):
    try:
        return Service(config, state_dir).request(request)
    except RequestError as exc:
        return error_response(exc.code, str(exc))
    except (OSError, KeyError, ValueError, sqlite3.Error) as exc:
        print(f"cti-gpu gateway: {exc}", file=sys.stderr)
        return error_response("internal_error", "reservation journal or server configuration is unavailable")


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--host", help="SSH alias or user@host for the Slurm submit host")
    command.add_argument("--config", type=Path, default=Path("/etc/opencti/gpu-reservations.json"))
    state_home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    command.add_argument("--state-dir", type=Path, default=state_home / "opencti/gpu")
    actions = command.add_subparsers(dest="operation", required=True)
    actions.add_parser("request", help="read one v1 JSON request on stdin")
    actions.add_parser("gateway", help="serve one local v1 request on the Slurm submit host")
    worker = actions.add_parser("worker", help="dispatch and reconcile reservations on the submit host")
    worker.add_argument("--once", action="store_true", help="process one pass through the journal")
    worker.add_argument("--interval", type=int, default=5, help="seconds between reconciliation passes")

    for operation in ("submit", "get", "list", "cancel"):
        action = actions.add_parser(operation)
        action.add_argument("--profile", required=True)
        if operation == "submit":
            action.add_argument("--reservation-id", help="saved UUIDv4 for retrying the same job")
            action.add_argument("--work-dir", required=True)
            action.add_argument("--time-minutes", required=True, type=int)
            action.add_argument("argv", nargs=argparse.REMAINDER, help="staged executable and its arguments")
        elif operation in ("get", "cancel"):
            action.add_argument("reservation_id")
    return command


def manual_request(args):
    request = {"schema": REQUEST, "operation": args.operation, "profile": args.profile}
    if args.operation == "submit":
        request["reservation_id"] = args.reservation_id or str(uuid.uuid4())
        request["job"] = {
            "work_dir": args.work_dir, "time_minutes": args.time_minutes,
            "argv": args.argv[1:] if args.argv[:1] == ["--"] else args.argv,
        }
        print(f"Reservation ID {request['reservation_id']}", file=sys.stderr, flush=True)
    elif args.operation in ("get", "cancel"):
        request["reservation_id"] = args.reservation_id
    return request


def main():
    command = parser()
    args = command.parse_args()
    if args.operation in ("worker", "gateway") and args.host:
        command.error("worker and gateway must run on the Slurm submit host")
    if args.operation == "worker":
        if args.interval < 1:
            command.error("worker interval must be positive")
        Service(args.config, args.state_dir).worker(args.once, args.interval)
        return 0

    machine = args.operation in ("request", "gateway")
    try:
        request = validate_request(read_request() if machine else manual_request(args))
        if args.host:
            reply = ssh_request(args.host, request)
        else:
            reply = local_request(args.config, args.state_dir, request)
    except RequestError as exc:
        reply = error_response(exc.code, str(exc))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"cti-gpu: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(reply, indent=None if machine else 2))
    return 0 if machine or reply["ok"] else 1
