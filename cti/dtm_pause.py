"""Controller-private handshake at a verified CPU case boundary."""
import json
import math
import time

from .dtm_pools import check, save
from .snapshots import read_regular
from .store import canonical, sha256

# A mailbox worker waits 300 seconds for its next command. Leave time for
# cancellation and the final receipt. Share this allowance across all pauses.
PAUSE_SECONDS = 240
PARKED = {"paused", "resuming"}
PENDING = PARKED | {"requested"}


def parked(task):
    return task["state"] == "running" and task.get("pause", {}).get("state") in PARKED


def boundary(directory, binding, completed, remaining, cancelled):
    """Called by the trusted collector before it sends another case."""
    request = directory / "pause.json"
    if not request.exists():
        return remaining
    record = json.loads(read_regular(request))
    check(record["binding"] == binding and type(record["sequence"]) is int, "Wrong pause allocation")
    prefix = "pause-" + str(record["sequence"])
    resume = directory / (prefix + ".go")
    if not resume.exists():
        start = time.monotonic()
        save(directory / (prefix + ".ready"), dict(record, completed=completed, expires=time.time() + remaining))
        while not resume.exists():
            if cancelled():
                return remaining
            if time.monotonic() - start >= remaining:
                save(directory / (prefix + ".expired"), record)
                return 0
            time.sleep(.05)
        remaining = max(0, remaining - (time.monotonic() - start))
    check(json.loads(read_regular(resume)) == record, "Wrong resume allocation")
    return remaining


def control(controller, job, body, action, actor):
    """The caller has already checked job ownership or administrator access."""
    check(set(body) == {"ticket", "identity", "sequence"} and type(body["sequence"]) is int
          and body["sequence"] > 0 and isinstance(body["identity"], str), "Supply ticket, identity and sequence")
    check(job["ticket"] == body["ticket"] and not job.get("gpu_job"), "Expected the original CPU ticket", 409)
    match = next(((tid, t) for tid, t in job["tasks"].items() if t.get("identity") == body["identity"]), None)
    check(match, "Unknown assignment", 404)
    tid, task = match
    previous = task.get("pause", {})
    current = previous.get("sequence", 0)
    seq = body["sequence"]
    if seq == current and (action == "pause" or previous["state"] not in ("requested", "paused")):
        return previous
    check(job["state"] == "running" and not job.get("cancel_requested") and task["state"] == "running"
          and task.get("case_count", 0) > 1 and not task["endpoint"].get("offline_seconds")
          and "pending_finish" not in task and (job["ticket"], tid) in controller.executions,
          "Choose a running multi-case CPU unit with streaming execution", 409)
    directory = controller.root / job["ticket"] / "units" / tid
    if action == "pause":
        check(seq == current + 1 and previous.get("state") not in PENDING, "Refresh the pause sequence", 409)
        check(not any(t.get("machine") == task["machine"] and t["state"] == "running"
                      and t.get("pause", {}).get("state") in PENDING
                      for j in controller.jobs.values() for t in j["tasks"].values()),
              "One waiting worker per machine profile", 409)
        from .dtm_managed import allocation
        token = dict(sequence=seq, binding=sha256(canonical(allocation(job, task))))
        save(directory / "pause.json", token)
        task["pause"] = dict(token, state="requested", requested_by=actor, requested=time.time())
    else:
        check(seq == current and previous.get("state") in ("requested", "paused"), "Stale resume request", 409)
        if previous["state"] == "requested":
            # Java still owns the active slot, even if the collector just stopped.
            save(directory / f"pause-{seq}.go", dict(sequence=seq, binding=previous["binding"]))
            previous["state"] = "withdrawn"
        else:
            previous["state"] = "resuming"
        previous["resume_by"] = actor
    save(controller.journal, controller.jobs)
    return task["pause"]


def advance(controller, job, tid):
    task = job["tasks"][tid]
    pause = task.get("pause")
    if not pause or pause["state"] not in ("requested", "resuming") or job.get("cancel_requested"):
        return
    directory = controller.root / job["ticket"] / "units" / tid
    seq = pause["sequence"]
    token = dict(sequence=seq, binding=pause["binding"])
    args = (task["machine"], job["ticket"], task["identity"])
    if pause["state"] == "requested":
        path = directory / f"pause-{seq}.ready"
        if not path.exists():
            return
        try:
            ack = json.loads(read_regular(path))
            check(ack == dict(token, completed=ack["completed"], expires=ack["expires"])
                  and type(ack["completed"]) is int and 0 < ack["completed"] < task["case_count"]
                  and math.isfinite(ack["expires"]), "Unverified pause acknowledgement", 409)
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            # Keep the slot charged until cleanup, without stopping other jobs.
            (directory.parent.parent / "TMmsgs" / ("dtm_cancel." + tid)).touch()
            pause["state"] = "invalid"
            save(controller.journal, controller.jobs)
            return
        check(controller.command("PAUSE", *args) == "PAUSED", "Cannot confirm inactive slot", 503)
        pause.update(state="paused", completed=ack["completed"], expires=ack["expires"])
    else:
        policy = controller.inventory.state["policies"][job["owner"]]
        if policy["pools"] and not set(job["pool"].split("/")) <= set(policy["pools"]):
            return
        reply = controller.command("RESUME", *args)
        if reply == "BUSY":
            return
        check(reply == "ACTIVE", "Cannot confirm active slot", 503)
        save(directory / f"pause-{seq}.go", token)
        pause.update(state="resumed", resumed=time.time())
    save(controller.journal, controller.jobs)


def finish(directory, task, cancelled):
    pause = task.get("pause")
    if pause and pause["state"] in PENDING:
        if (directory / f"pause-{pause['sequence']}.expired").exists():
            pause["state"] = "expired"
        else:
            pause["state"] = "cancelled" if cancelled else "ended"
