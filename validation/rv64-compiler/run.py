"""Run the prepared qualification through the standard Submit tests and Java dTM path."""

import argparse
import json
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti import dtm_provider
from cti.store import Store
from cti.test_launcher import TestLauncher
from prepare import PRESET, PROFILES


def wait_for_receipts(queue, jobs, timeout):
    deadline = time.monotonic() + timeout
    pending = list(jobs)
    while pending:
        for job in pending.copy():
            state = queue.observation(job).get("state")
            if state in ("cancelled", "error") or (
                    state == "done" and (queue.ticket_dir(job) / "done.json").is_file()):
                pending.remove(job)
                print(job["run_id"], state, job["tests"], flush=True)
        if not pending or time.monotonic() >= deadline:
            break
        time.sleep(.5)
    return pending


def run(state_dir, spool, data):
    store = Store(state_dir.resolve(strict=True))
    plans = data["plans"]
    specs = json.loads(PROFILES.read_bytes())
    if (data["preset"] != PRESET or len(plans) != len(specs)
            or {p["source"] for p in plans} != specs.keys()
            or any(len(p["cases"]) != 1 for p in plans)):
        raise ValueError("Expected one prepared plan per qualified profile")
    records = store.records()
    if list(TestLauncher.tickets(records)) or any(r["kind"] == "run" for r in records):
        raise ValueError("Use a fresh qualification store")
    queue = dtm_provider.DtmQueue(store, spool.resolve(strict=True))
    if not queue.heartbeat():
        raise ValueError("No Java dTM scheduler heartbeat in the qualification spool")
    image = data["image_id"]
    launcher = TestLauncher(ROOT, store, [store], {image: "Open64 RV64 qualified"}, dtm=queue)
    try:
        ticket = uuid.uuid4().hex
        launcher.submit({"request_id": ticket, "compiler": image, "machine": dtm_provider.TARGET,
                         "preset": PRESET, "tests": [p["cases"][0] for p in plans]})
        print("Submission", ticket, flush=True)
        jobs = launcher.ticket(ticket, store.records())["jobs"]
        try:
            if wait_for_receipts(queue, jobs, 300):
                raise TimeoutError(f"Timed out waiting for dTM submission {ticket}")
        except (TimeoutError, KeyboardInterrupt):
            launcher.cancel_provider_ticket(ticket, dtm_provider.TARGET)
            pending = wait_for_receipts(queue, jobs, 30)
            if pending:
                print("Shutdown unconfirmed for", [j["run_id"] for j in pending], file=sys.stderr)
            raise
        result = launcher.status(ticket)
        print(json.dumps(result, indent=2))
        if len(jobs) != len(plans) or any(j["state"] != "completed" or j["totals"] != [1, 1, 0]
                                                for j in result["jobs"]):
            raise ValueError("Incomplete qualification submission")
    finally:
        launcher.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--spool", type=Path, required=True)
    parser.add_argument("--plans", type=Path, required=True)
    args = parser.parse_args()
    run(args.state_dir, args.spool, json.loads(args.plans.read_bytes()))
