"""Replace the managed JVM under the controller lock, retaining live worker transports."""
import subprocess
import time
from uuid import uuid4

from .dtm_pause import parked
from .dtm_pools import check, save


def shutdown(process):
    try:
        process.stdin.close()
    except BrokenPipeError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.terminate()
        process.wait(timeout=10)
    finally:
        process.stdout.close()


def restore_group(controller, job):
    ticket, group = job["ticket"], job["group"]
    if job.get("gpu_job"):
        selection = job["gpu"]["pool"] + ":" + job["gpu"]["machine"]
    else:
        selection = job["placement"]
    cmd = controller.command
    check(cmd("RESTORE", job["owner"], job["priority"], selection, "Linux", job["arch"],
              "null", 0, "scheduler.log", "native", "None", ticket, ticket,
              job.get("minimum_cpus", 1), group) == "GRPOPEN%" + group, "Cannot restore group", 503)
    queued = False
    for tid, task in job["tasks"].items():
        if task["state"] not in ("running", "queued"):
            continue
        ident = task["identity"]
        check(cmd("RUN", ticket, tid, ident.split(":", 2)[2]) == "ACCEPT%" + ident,
              "Cannot restore task identity", 503)
        if task["state"] == "queued":
            queued = True
        else:
            check(cmd("REJOIN", ticket, tid, task["machine"], task["grant_generation"]) == "OK",
                  "Cannot rejoin worker", 503)
            if parked(task):
                check(cmd("PAUSE", task["machine"], ticket, ident) == "PAUSED", "Cannot restore paused slot", 503)
            # COMPLETE can be in flight in the old JVM. Its FINISH is consumed only once.
            if "pending_finish" in task or task.get("gpu_result"):
                cmd("COMPLETE", ticket, ident, task.get("pending_finish", 0))
    if queued:
        check(cmd("CLSGRP", ticket) == "GRPQUEUED%" + group, "Cannot restore queue", 503)


def handover(controller, actor, body):
    from .dtm_managed import TERMINAL
    check(set(body) == {"scheduler", "reason"} and isinstance(body["reason"], str)
          and 0 < len(body["reason"].strip()) <= 240, "Supply the scheduler generation and reason")
    previous = controller.last_handover
    if previous and body["scheduler"] == previous["from"] and previous["scheduler"] == controller.epoch:
        check(body["reason"] == previous["reason"] and actor == previous["actor"], "Handover already applied", 409)
        return previous
    check(body["scheduler"] == controller.epoch, "Refresh the scheduler generation", 409)
    check(not any(j["state"] in ("unknown", "cancelling") for j in controller.jobs.values()),
          "Resolve unknown allocations or wait for cancellation before handover", 409)
    jobs = [j for j in controller.jobs.values() if j["state"] not in TERMINAL and j["group"] is not None]
    old = controller.java
    new = controller.start_java()
    try:
        # Only the controller consumes START. Unread proposals have never launched a worker.
        controller.command("HEALTH", 0)
        controller.java = new
        check(controller.command("VERSION") == "MANAGED%6", "Incompatible replacement scheduler", 503)
        if controller.claims:
            check(controller.command("DRAINED") == "DRAINED", "Rebuild scheduler for shared hosts", 503)
        high = max((int(j["group"]) for j in controller.jobs.values() if j.get("group")), default=1)
        controller.command("COUNTER", high)
        controller.inventory.apply()
        controller.command("HOLD", *sorted(controller.reservations.held))
        for job in jobs:
            restore_group(controller, job)
        receipt = {"from": controller.epoch, "scheduler": uuid4().hex, "actor": actor,
                   "reason": body["reason"], "groups": len(jobs), "at": int(time.time())}
        controller.command("HEALTH", controller.inventory.healthy_until)
        save(controller.root / "handover.json", receipt)
    except Exception:
        controller.java = old
        controller.error = None
        shutdown(new)
        controller.command("HEALTH", controller.inventory.healthy_until)
        raise
    controller.epoch = receipt["scheduler"]
    controller.last_handover = receipt
    shutdown(old)
    return receipt
