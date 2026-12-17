"""History of Java dTM submissions and attempts from the results store."""

from collections import defaultdict

from .dtm_provider import TARGET
from .records import identity
from .run_matrix import started_at
from .test_launcher import CANCELLED_BEFORE_REMOTE, CANCEL_REQUEST, NATIVE_CANCEL, TestLauncher


def history(store, *, run_id=None, ticket=None, before=None, limit=50):
    records = store.records()
    latest = {}
    for record in records:
        key = record["kind"], tuple(record["key"])
        if key not in latest or latest[key]["version"] < record["version"]:
            latest[key] = record
    jobs = {}
    _, _, errors, cancellation = TestLauncher.index(latest.values())
    pruned = False
    for request, receipt in TestLauncher.tickets(latest.values()):
        for job in receipt["jobs"]:
            if job.get("target") == TARGET:
                jobs[job["run_id"]] = (request, receipt, job)
        if request == ticket and receipt.get("pruned") and receipt["selection"].get("machine") == TARGET:
            pruned = True

    attempts = defaultdict(list)
    runs = []
    for (kind, key), record in latest.items():
        data = record["data"]
        if kind == "attempt" and (run_id or ticket):
            manifest = latest.get(("manifest", key), {}).get("data", {})
            attempts[key[:2]].append({
                "id": identity("attempt", list(key)), "test": key[2], "state": data["status"],
                "tag": data.get("raw_tag"), "capture": manifest.get("state"),
            })
        if kind != "run":
            continue
        identifier = identity("run", list(key))
        if (data.get("target_id") or (TARGET if identifier in jobs else None)) != TARGET:
            continue
        if run_id and run_id != identifier:
            continue
        request, receipt, job = jobs.get(identifier, (None, {}, {}))
        if ticket and ticket != request:
            continue
        when = started_at(data)
        if before and (not when or when.date() >= before):
            continue
        markers = cancellation.get(job.get("run_key"), ())
        state = data["state"]
        if state == "incomplete" and {CANCEL_REQUEST, NATIVE_CANCEL}.issubset(markers):
            state = "cancelled"
        runs.append((key, when, {
            "id": identifier, "ticket": request, "campaign": key[0], "label": data["label"],
            "state": state, "started_at": data.get("started_at"),
            "submitted_at": receipt.get("submitted_at"), "totals": data.get("totals"),
            "compiler": data.get("compiler"), "worker_image": data.get("worker_image"),
        }))
    # Queued submissions have a durable ticket before the scheduler creates a run.
    observed = {identity("run", list(key)) for kind, key in latest if kind == "run"}
    queued = []
    if not before:
        for identifier, (request, receipt, job) in jobs.items():
            if (identifier not in observed and (not run_id or identifier == run_id)
                    and (not ticket or request == ticket)):
                markers = cancellation.get(job["run_key"], ())
                state = "queued"
                if job["run_key"] in errors:
                    state = "error"
                elif CANCELLED_BEFORE_REMOTE in markers:
                    state = "cancelled"
                elif markers:
                    state = "cancelling"
                queued.append({"id": identifier, "ticket": request, "campaign": job["campaign"],
                               "state": state,
                               "submitted_at": receipt.get("submitted_at"),
                               "tests": job["tests"]})
    runs.sort(key=lambda item: (item[1].isoformat() if item[1] else "", item[0]), reverse=True)
    queued.sort(key=lambda item: (item["submitted_at"] or "", item["id"]), reverse=True)
    results = queued + [{**data, **({"attempts": sorted(attempts[key], key=lambda entry: (entry["test"], entry["id"]))}
                                    if run_id or ticket else {})}
                        for key, _, data in runs]
    return {"provider": TARGET, "total": len(results), "runs": results[:limit],
            **({"pruned": True} if pruned else {})}
