#!/usr/bin/env python3
"""Read stored Java dTM results or administer the configured live scheduler."""

import argparse
from datetime import date
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def dashboard_request(args):
    from cti.execution_providers import ROOT as API

    connection = HTTPConnection("127.0.0.1", args.port, timeout=10)
    token = os.environ.get("OPENCTI_CLIENT_TOKEN")
    body = None
    headers = {}
    if args.action == "capabilities":
        path = f"{API}/java-dtm/capabilities"
    else:
        path = f"{API}/java-dtm/jobs/{args.ticket}/{args.action}"
    if args.action == "cancel":
        if not token:
            raise ValueError("Set OPENCTI_CLIENT_TOKEN to the dashboard's non-browser client credential.")
        headers["Authorization"] = f"Bearer {token}"
    try:
        connection.request("POST" if args.action == "cancel" else "GET", path, body, headers)
        response = connection.getresponse()
        payload = json.load(response)
        if response.status >= 400:
            raise ValueError(payload.get("error", {}).get("message", response.reason))
        return payload["data"]
    finally:
        connection.close()


def main():
    argv = sys.argv[1:]
    if argv and (argv[0] == "classic" or (argv[0].startswith("-") and argv[0] not in {"-h", "--help"})):
        library = ROOT / "dtm/lib"
        if not (library / "dtm_admin.py").is_file():
            sys.exit("Classic pool administration requires a full OpenCTI checkout.")
        sys.path.insert(0, str(library))
        from dtm_admin import main as classic
        return classic(argv[1:] if argv[0] == "classic" else argv)
    from cti.dtm_history import history
    from cti.execution_providers import TICKET_PATTERN
    from cti.records import SHA256, StoreError
    from cti.store import Store
    parser = argparse.ArgumentParser(description=__doc__, epilog="Use dtm.py classic --help for Classic Java pool administration.")
    commands = parser.add_subparsers(dest="action", required=True)
    read = commands.add_parser("history", help="read historical dTM results from the local database")
    read.add_argument("--state-dir", type=Path, required=True)
    select = read.add_mutually_exclusive_group()
    select.add_argument("--run-id")
    select.add_argument("--ticket")
    read.add_argument("--before", type=date.fromisoformat, metavar="YYYY-MM-DD")
    read.add_argument("--limit", type=int, default=50)
    for name in ("capabilities", "results", "cancel"):
        operation = commands.add_parser(name)
        operation.add_argument("--port", type=int, required=True, help="local dashboard port")
        if name != "capabilities":
            operation.add_argument("ticket")
    for name in ("pause", "resume"):
        operation = commands.add_parser(name, help=f"{name} a streaming managed CPU unit between cases")
        operation.add_argument("run_key", help="managed job run key")
        operation.add_argument("task", type=int, help="positive unit task number")
        operation.add_argument("--dtm-port", type=int, default=os.getenv("OPENCTI_DTM_PORT"),
                               help="managed controller port on loopback, using OPENCTI_DTM_TOKEN")
        operation.add_argument("--sequence", type=int, default=1, help="pause and resume pair number, starting at 1")
    args = parser.parse_args()
    if getattr(args, "ticket", None) is not None and not re.fullmatch(TICKET_PATTERN, args.ticket):
        parser.error("use a 32-character dTM submission ID")
    try:
        if args.action in ("pause", "resume"):
            sys.path.insert(0, str(ROOT / "dtm/lib"))
            from dtm_reservation_client import request
            if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.run_key)
                    or args.task < 1 or args.sequence < 1 or not args.dtm_port):
                parser.error("Supply a run key, positive task and sequence, and managed port")
            route = "jobs/" + args.run_key
            job = request(args.dtm_port, route)
            task = job["tasks"].get(str(args.task))
            if not task or not task.get("identity"):
                parser.error("Unknown managed CPU assignment")
            result = request(args.dtm_port, route + "/" + args.action,
                             dict(ticket=job["ticket"], identity=task["identity"], sequence=args.sequence))
        elif args.action == "history":
            if args.run_id is not None and not SHA256.fullmatch(args.run_id):
                parser.error("use a 64-character run ID")
            if args.limit < 1:
                parser.error("--limit must be positive")
            result = history(Store(args.state_dir), run_id=args.run_id, ticket=args.ticket,
                             before=args.before, limit=args.limit)
        else:
            if not 0 < args.port < 65536:
                parser.error("--port must be from 1 to 65535")
            result = dashboard_request(args)
    except (OSError, ValueError, StoreError) as error:
        parser.exit(1, f"dTM command failed: {error}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
