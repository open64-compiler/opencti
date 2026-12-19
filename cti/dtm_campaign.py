"""Combine linked CPU attempts without modifying their execution records."""
import json
import os

from .dtm_worker import ASSIGNMENT, RECEIPT
from .native_harness import latest
from .records import identity
from .dtm_pools import check
from .snapshots import read_regular
from .store import Store


def interrupted_unit(directory, binding, task):
    """Only retry a verified, interrupted execution with no recorded verdict."""
    try:
        state = directory / "state"
        group, tid, unit = binding["identity"].split(":", 2)
        messages = directory.parent.parent / "TMmsgs"
        if (directory.name != tid or task["unit"] != unit
                or any(path.is_symlink() for path in (directory.parent, directory, state))
                or any(os.path.lexists(directory / path) for path in
                       ("returned.json", "receipt.json", "transfer.json", "ack.json"))
                or any(os.path.lexists(messages / (prefix + tid)) for prefix in ("result.", "dtm_cancel."))
                or json.loads(read_regular(directory / "allocation.json")) != binding):
            return False
        records = Store(state).records()
        assigned = latest(records, "annotation", [ASSIGNMENT])["data"]
        if (assigned["group"] != group or assigned["task"] != tid
                or any(assigned[k] != task[k] for k in ("unit", "plan_id", "run_key"))
                or latest(records, "annotation", [RECEIPT])):
            return False
        active = set()
        for row in records:
            if row["kind"] != "attempt":
                continue
            data = row["data"]
            if row["key"][1] != task["run_key"] or data["status"] not in ("running", "planned"):
                return False
            if data["status"] == "running":
                dispatch = data["native_dispatch"]
                if (dispatch["engine"] != binding["engine"] or dispatch["program_sha256"] != binding["program"]
                        or dispatch.get("process") != binding.get("process")
                        or dispatch["container_id"] != binding.get("container")):
                    return False
                active.add(identity("attempt", row["key"]))
        if len(active) != 1:
            return False
        output = state / "native-work" / active.pop() / "output"
        return not output.is_symlink() and all(path.name == "progress.json" for path in output.iterdir())
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False


def schedule_retry(job):
    job.pop("retry_pending", None)
    if (not job.get("retry_lost") or job.get("gpu_job") or job["state"] != "incomplete"
            or job.get("cancel_requested") or job.get("retry_key") or job.get("retry_error")
            or job.get("attempt", 1) >= 3):
        return
    missing = [t for t in job["tasks"].values() if t["state"] != "completed"]
    if missing and all(t["state"] == "failed" and t.get("retryable") and t.get("worker_lost") for t in missing):
        job["retry_pending"] = True


def campaign(jobs, root):
    """Pick the latest assignment of each original unit, including untouched siblings."""
    check(not root.get("retry_of") and not root.get("gpu_job"), "Choose an original CPU run key", 409)
    current = root
    keys, units = [], {}
    while True:
        key = current["run_key"]
        check(key not in keys and len(keys) < 3, "Invalid dTM retry chain", 409)
        keys.append(key)
        for task in current["tasks"].values():
            unit = task["unit"]
            previous = units.get(unit)
            check((current is root and previous is None) or
                  (current is not root and previous and previous["state"] == "failed"
                   and previous["plan_id"] == task["plan_id"] and previous["job"] != key),
                  "Retry differs from original unit selection", 409)
            units[unit] = dict(task, job=key)
        if not current.get("retry_key"):
            break
        child = jobs.get(current["retry_key"])
        check(child and child.get("retry_of") == key and child["plan"] == root["plan"]
              and child["owner"] == root["owner"], "Unverified dTM retry link", 409)
        current = child

    state = "retrying" if current.get("retry_pending") else current["state"]
    totals = None
    done = [t for t in units.values() if t["state"] == "completed"]
    if state == "completed":
        if len(done) != len(units):
            state = "incomplete"
        else:
            items = [a for task in done for a in task["attempts"]]
            check(len({a["test"] for a in items}) == len(items), "Duplicate campaign result", 409)
            totals = [len(items), sum(a["status"] == "passed" for a in items),
                      sum(a["status"] == "failed" for a in items)]
    return {"run_key": root["run_key"], "plan": root["plan"], "owner": root["owner"],
            "state": state, "totals": totals, "jobs": keys, "units": units,
            "completed_units": len(done), "unit_count": len(units),
            "retry_error": current.get("retry_error")}
