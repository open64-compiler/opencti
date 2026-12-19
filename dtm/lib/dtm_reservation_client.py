"""Classic-style lock requests for the authenticated managed dTM controller."""
from http.client import HTTPConnection, HTTPException
import json
import os
import re
import time
from uuid import uuid4


def options(parser):
    parser.add_argument("--dtm-port", type=int, default=os.getenv("OPENCTI_DTM_PORT"),
                        help="use the managed controller on loopback and OPENCTI_DTM_TOKEN")
    parser.add_argument("--operation", help="managed reservation ID for retry or release")


def request(port, path="pools", body=None):
    token = os.environ.get("OPENCTI_DTM_TOKEN")
    if not token or not 1 <= port <= 65535:
        raise ValueError("Set OPENCTI_DTM_TOKEN and specify a valid managed port")
    http = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        http.request("GET" if body is None else "POST", "/v1/dtm/" + path,
                     None if body is None else json.dumps(body),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = http.getresponse()
        result = json.load(response)
        if response.status != 200:
            raise ValueError(result["error"]["message"])
        return result["data"]
    except HTTPException as exc:
        raise OSError("Lost connection to the managed scheduler") from exc
    finally:
        http.close()


def acquire(args, machines, duration, wait):
    if args.config or args.priority != 2 or duration > 1440 or wait > 1440:
        raise ValueError("Managed FIFO locks accept up to 1440 minutes and use the pool credential")
    if os.getenv("DTM_GROUP_ID") and os.getenv("DTM_TASK_ID"):
        raise ValueError("Request an external managed reservation outside a running task")
    snapshot = request(args.dtm_port)
    key = args.operation or uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", key):
        raise ValueError("Invalid managed operation ID")
    previous = next((r for r in snapshot["reservations"] if r["operation"] == key), None)
    if previous:
        chosen = previous["machine"]
        if previous["owner"] != snapshot["actor"] or chosen not in machines:
            raise ValueError("The operation belongs to another machine")
    else:
        candidates = [h for h in machines if h in snapshot["performance_hosts"]
                      and snapshot["machines"].get(h, {}).get("status") in ("ready", "busy", "performance hold")]
        if not candidates:
            raise ValueError("No eligible managed performance host")
        chosen = min(candidates, key=lambda h: snapshot["machines"][h]["status"] != "ready")
    body = dict(operation=key, machine=chosen, duration_seconds=duration * 60,
                wait_seconds=(wait or 1440) * 60, reason=args.info)
    try:
        row = request(args.dtm_port, "reservations", body)
        while row["state"] == "waiting" and not args.reserve:
            time.sleep(.5)
            row = request(args.dtm_port, "reservations", body)
        if row["state"] not in {"active", "waiting"}:
            raise ValueError("Reservation " + key + " is " + row["state"])
        print(json.dumps(row) if args.reserve else chosen)
    except KeyboardInterrupt:
        current = request(args.dtm_port, "reservations")
        if any(r["operation"] == key and r["owner"] == snapshot["actor"] for r in current):
            request(args.dtm_port, "reservations/" + key + "/release", {})
        raise ValueError("Interrupted request released") from None
    except OSError as exc:
        raise ValueError(f"Check the managed queue or retry with --operation {key}") from exc


def release(args, machine):
    if args.config:
        raise ValueError("Choose the managed port or the Classic configuration")
    data = request(args.dtm_port)
    matches = [r for r in data["reservations"] if r["owner"] == data["actor"] and r["machine"] == machine
               and (r["operation"] == args.operation if args.operation else r["state"] == "active")]
    if len(matches) != 1:
        raise ValueError("Specify exactly one owned reservation with --operation")
    row = request(args.dtm_port, "reservations/" + matches[0]["operation"] + "/release", {})
    if row["state"] != "released":
        raise ValueError("Reservation is " + row["state"])
    print("Machine released: " + machine)
    return 0
