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


def current_task(snapshot, *, returned=False):
    group, tid, key = (os.getenv(k) for k in ("DTM_GROUP_ID", "DTM_TASK_ID", "OPENCTI_DTM_RUN_KEY"))
    if not (group or tid or key):
        return None, None
    if not (group and tid and key):
        raise ValueError("Task locks require DTM_GROUP_ID, DTM_TASK_ID and OPENCTI_DTM_RUN_KEY")
    for job in snapshot["jobs"]:
        if (job["run_key"] == key and job["owner"] == snapshot["actor"]
                and (returned or job["state"] == "running") and str(job["group"]) == group):
            task = job["tasks"].get(tid)
            if (task and task.get("identity") and task.get("machine")
                    and (task["state"] == "running" or (returned and task["state"] == "completed"))):
                return dict(run_key=key, ticket=job["ticket"], identity=task["identity"]), task["machine"]
    raise ValueError("Expected an owned, running CPU or GPU assignment")


def acquire(args, machines, duration, wait):
    if args.config or duration > 1440 or wait > 1440:
        raise ValueError("Managed locks accept up to 1440 minutes and use the pool credential")
    snapshot = request(args.dtm_port)
    key = args.operation or uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", key):
        raise ValueError("Invalid managed operation ID")
    previous = next((r for r in snapshot["reservations"] if r["operation"] == key), None)
    ref, assigned = current_task(snapshot, returned=bool(previous))
    if args.keep_after_return and not ref:
        raise ValueError("--keep-after-return requires a managed CPU task")
    if ref and args.priority is not None:
        raise ValueError("Select one performance host and omit priority for a task lock")
    if previous:
        original = previous.get("request", previous)
        candidates = [original["machine"], *original.get("alternatives", [])]
        if previous["owner"] != snapshot["actor"] or not set(candidates).issubset(machines):
            raise ValueError("The operation belongs to another machine")
    else:
        candidates = [h for h in dict.fromkeys(machines) if h in snapshot["performance_hosts"]
                      and snapshot["machines"].get(h, {}).get("status") in ("ready", "busy", "performance hold")]
        if ref:
            source = snapshot["machines"][assigned]["arch"]
            candidates = [h for h in candidates if snapshot["machines"][h]["arch"] == source]
            # Preserve the Classic preference for the current assignment.
            candidates = [assigned] if assigned in candidates else candidates[:1]
        if not candidates:
            raise ValueError("No eligible managed performance host")
    body = dict(operation=key, machine=candidates[0], duration_seconds=duration * 60,
                wait_seconds=(wait or 1440) * 60, reason=args.info)
    if len(candidates) > 1:
        body["alternatives"] = candidates[1:]
    if ref:
        body["task"] = ref
        if args.keep_after_return:
            body["keep_after_return"] = True
    if args.priority is not None:
        body["priority"] = args.priority
    try:
        row = request(args.dtm_port, "reservations", body)
        while row["state"] == "waiting" and not args.reserve:
            time.sleep(.5)
            row = request(args.dtm_port, "reservations", body)
        if row["state"] not in {"active", "waiting"}:
            raise ValueError("Reservation " + key + " is " + row["state"])
        print(json.dumps(row) if args.reserve else row["machine"])
    except KeyboardInterrupt:
        current = request(args.dtm_port, "reservations")
        if any(r["operation"] == key and r["owner"] == snapshot["actor"]
               and r.get("request") == body for r in current):
            request(args.dtm_port, "reservations/" + key + "/release", {})
            raise ValueError("Interrupted request released") from None
        raise ValueError(f"Interrupted request. Check operation {key}") from None
    except OSError as exc:
        raise ValueError(f"Check the managed queue or retry with --operation {key}") from exc


def release(args, machine):
    if args.config:
        raise ValueError("Choose the managed port or the Classic configuration")
    data = request(args.dtm_port)
    ref, _ = current_task(data, returned=True)
    matches = [r for r in data["reservations"] if r["owner"] == data["actor"]
               and (r["machine"] == machine or (args.operation and r.get("request", {}).get("machine") == machine))
               and (not ref or r.get("task") == ref)
               and (r["operation"] == args.operation if args.operation else r["state"] == "active")]
    if len(matches) != 1:
        raise ValueError("Specify exactly one owned reservation with --operation")
    row = request(args.dtm_port, "reservations/" + matches[0]["operation"] + "/release", {})
    if row["state"] != "released":
        raise ValueError("Reservation is " + row["state"])
    print("Machine released: " + row["machine"])
    return 0
