"""Exercise retry-safe collection, evidence retention and recovery with native Docker."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.ingest import archive_files
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, StoreError, canonical, sha256
from validation.phase1.acceptance import read_json
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_02 import MASTER, TESTS, write_inputs
from validation.phase2.check_p2_03 import (
    controller, named_worker, post, require, row_for, setup, terminal, verify_starts, wait_for,
)

FULL_DISK = """
import errno
import sqlite3
import cti.store as store_module

def store_fault(event):
    if event == 'before_object_rename' and not marker.with_suffix('.space-restored').exists():
        first = marker.with_suffix('.first-object')
        if not first.exists():
            first.touch()
            return
        sqlite_full = marker.with_suffix('.sqlite-full')
        if not sqlite_full.exists():
            sqlite_full.touch()
            raise sqlite3.OperationalError('database or disk is full')
        marker.with_suffix('.filesystem-full').touch()
        raise OSError(errno.ENOSPC, 'injected disk exhaustion installing a collected object')

store_module.boundary = store_fault
"""


def stopped_result(output, worker, dependencies=False):
    store, config, headers = setup(output, worker.image)
    if dependencies:
        inputs = output / "inputs.tar"
        entries = write_inputs(inputs, changed=True)
        options = json.loads(config.read_text())
        options.update(inputs_archive=str(inputs), approved_masters={TESTS[0]: sha256(entries[MASTER].data)})
        config.write_bytes(canonical(options))
    with controller(store, config, hold="before_collection") as (process, url, marker, _):
        plan = post(url, "/v1/run-plans", headers, {"test": TESTS[0]} if dependencies else {"case": "FT03"})
        store.checkpoint()
        route = f"/v1/run-plans/{plan['id']}/submissions"
        started = time.time()
        job = post(url, route, headers, {"submission_key": "collection"})
        wait_for(marker.exists, 45)
        row = row_for(store, job)
        require(row["docker_job"]["execution"]["state"] == "completed" and row["totals"] is None,
                "execution was counted before collection")
        container = named_worker(worker, store, job)
        require(container.state == "exited" and container.exit_code == 0, "worker was still active during collection")
        process.kill()
        process.wait()
    return store, config, headers, job, plan, route, started, container


def retained_evidence(store, job):
    rows = store.records()
    pins = [r for r in rows if r["kind"] == "pin" and r["key"] == ["docker-retention:" + job["id"]]]
    key = ["phase2-local-docker", job["id"], row_for(store, job)["docker_plan"]["test"], "original"]
    attempts = [r["version"] for r in rows if r["kind"] == "attempt" and r["key"] == key]
    manifests = [r for r in rows if r["kind"] == "manifest" and r["key"] == key]
    acknowledgements = [r for r in rows if r["kind"] == "collection" and r["key"] == key]
    require(attempts == [1, 2] and len(manifests) == len(pins) == len(acknowledgements) == 1,
            "collection changed the attempt identity or installed duplicate evidence")
    require(acknowledgements[0]["data"]["state"] == "acknowledged", "missing collection acknowledgement")
    artifacts = {entry["path"]: entry["sha256"] for entry in manifests[0]["data"]["entries"]}
    return pins[0]["data"]["roles"], artifacts


def restore_checks(store, output, job, roles):
    with store.locked():
        head, transactions = store.history()
    checkpoint = head["checkpoint"]["sequence"]
    entry = next(entry for entry, _ in transactions if entry["transaction_id"] == "docker-collect:" + job["id"])
    sequence = entry["sequence"]
    require(sequence > checkpoint + 1, "collection and pins must be in the committed tail")
    backup = store.export(output / "backup")
    expected = store.records()
    require(backup.recover() == head["sequence"] and backup.records() == expected,
            "checkpoint plus complete tail failed to restore exact records")
    require(backup.commit(entry["transaction_id"], entry["records"]) == sequence and backup.records() == expected,
            "duplicate acknowledgement changed restored state")
    for digest in roles.values():
        require(backup.read_object(digest) == store.read_object(digest), "restored retention object differs")
    rejected = []
    for fault in ("missing-tail", "truncated-tail", "reordered-tail", "modified-tail", "missing-object", "changed-object"):
        copy = Store(shutil.copytree(backup.root, output / fault, ignore=shutil.ignore_patterns("projection.sqlite3")))
        tail = copy.journal_file(sequence)
        obj = copy.object_file(roles["results.tar"])
        if fault == "missing-tail":
            tail.unlink()
        elif fault == "truncated-tail":
            tail.write_bytes(tail.read_bytes()[:100])
        elif fault == "reordered-tail":
            tail.write_bytes(copy.journal_file(sequence - 1).read_bytes())
        elif fault == "modified-tail":
            tail.write_bytes(canonical({**entry, "transaction_id": "modified-acknowledgement"}))
        elif fault == "missing-object":
            obj.unlink()
        else:
            obj.write_bytes(obj.read_bytes() + b"corrupt")
        try:
            copy.recover()
        except StoreError:
            require(not copy.database.exists(), "invalid recovery published a SQLite projection")
            rejected.append(fault)
        else:
            raise RuntimeError(f"recovery accepted {fault}")
    return {"checkpoint": checkpoint, "acknowledgement": sequence, "rejected": rejected}


def resume(output, worker):
    store, config, headers, job, plan, route, started, container = stopped_result(output, worker, dependencies=True)
    spool = store.root / "docker-work" / job["id"]
    unowned = spool.parent / "unowned"
    unowned.mkdir()
    streams = {p.name: sha256(p.read_bytes()) for p in spool.rglob("*") if p.is_file() and p.suffix in (".stdout", ".stderr")}
    require(streams, "worker did not leave diagnostic streams")
    before, objects = store.records(), set((store.root / "objects").iterdir())
    offline = {**os.environ, "DOCKER_CONTEXT": "", "DOCKER_HOST": f"unix://{output}/missing.sock"}
    path = f"/v1/jobs/{job['id']}"
    with controller(store, config, hold="after_collection", env=offline, setup_code=FULL_DISK) as (process, url, marker, _):
        def full():
            current = read_json(url, path)
            return (marker.with_suffix(".filesystem-full").exists()
                    and (current["collection"]["error"] or {}).get("code") == "collection_storage_full")

        wait_for(full)
        pending = read_json(url, path)
        require(pending["state"] == "collecting" and pending["execution"]["state"] == "completed", str(pending))
        require(post(url, route, headers, {"submission_key": "collection"}) == pending, "retry changed pending job")
        require(before == store.records() and set((store.root / "objects").iterdir()) > objects,
                "disk exhaustion did not occur after a staged object and before acknowledgement")
        require(spool.is_dir() and named_worker(worker, store, job).id == container.id,
                "pending resources were removed during disk exhaustion")
        marker.with_suffix(".space-restored").touch()
        wait_for(marker.exists)
        require(named_worker(worker, store, job).id == container.id and spool.is_dir(),
                "the worker or spool disappeared before cleanup was allowed")
        roles, artifacts = retained_evidence(store, job)
        require(all(artifacts.get(name) == digest for name, digest in streams.items()), "available diagnostics changed")
        process.kill()
        process.wait()

    recovery = restore_checks(store, output, job, roles)
    obj = store.object_file(roles["results.tar"])
    saved = output / "saved-result"
    obj.rename(saved)
    try:
        rejected = subprocess.run(
            [sys.executable, "-B", "-m", "cti.serve", "--state-dir", str(store.root), "--docker-config",
             str(config), "--port", "0"], cwd=ROOT, capture_output=True, timeout=10,
        )
        require(rejected.returncode != 0 and b"missing or unreadable store file" in rejected.stderr + rejected.stdout,
                "controller accepted an incomplete recovery")
        with store.locked():
            require(store.history()[0]["sequence"] >= recovery["acknowledgement"], "the committed tail changed")
        require(spool.is_dir() and container.id in inventory()["container"], "failed recovery enabled cleanup")
    finally:
        saved.rename(obj)
    store.database.unlink()
    store.recover()

    with controller(store, config) as (_, url, _, _):
        completed = terminal(url, job, "completed")
        wait_for(lambda: not row_for(store, job)["docker_dispatch"]["cleanup_pending"])
        before = store.records()
        require(post(url, route, headers, {"submission_key": "collection"}) == completed and store.records() == before,
                "completed retry was not idempotent")
        require(completed["result_tag"] == "SuccessExec" and completed["collection"]["state"] == "acknowledged",
                "legacy verdict changed during collection recovery")
    require(not spool.exists() and unowned.is_dir() and named_worker(worker, store, job) is None,
            "owned cleanup missed its target or removed unrelated data")
    require(roles["inputs.tar"] == plan["input_sha256"] and roles["expected.out"] == plan["baseline_sha256"],
            "retention pins changed the plan inputs or baseline")
    require({"compile.sh", "link.sh", "run.sh", "results.tar"} <= roles.keys(), "original recipes or archive were unpinned")
    inputs = archive_entries(store.read_object(roles["inputs.tar"]))
    require(inputs["dependencies/shared.h"] != inputs["dependencies/shared.H"], "case-distinct dependencies were lost")
    require(retained_evidence(store, job) == (roles, artifacts), "cleanup changed native evidence")
    verify_starts(store, job, started, 1, container.id)
    return {"job": completed, "pinned": roles, "retained_diagnostics": streams, "recovery": recovery,
            "storage_faults": ["sqlite_full", "enospc"], "starts": 1}


def rejected_transfer(output, worker, fault):
    store, config, _, job, _, _, started, container = stopped_result(output, worker)
    spool = store.root / "docker-work" / job["id"]
    archive = spool / "output/results.tar"
    try:
        if fault == "corrupt":
            raw = archive.read_bytes()
            archive.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        elif fault == "truncated":
            archive.write_bytes(archive.read_bytes()[:-1024])
        elif fault == "missing":
            archive.unlink()
        else:
            regular = archive_files(archive.read_bytes())
            del regular["work/Regression/FT03/output_mismatch.compile.sh"]
            changed = pack({name: Entry(0o644, data) for name, data in regular.items()})
            archive.write_bytes(changed)
            archive.with_name("results.sha256").write_text(sha256(changed) + "\n")
        with controller(store, config) as (_, url, _, _):
            code = "transfer_invalid" if fault in ("corrupt", "truncated") else "result_unavailable"
            result = terminal(url, job, "incomplete", code)
            key = f"/v1/runs/{job['run_id']}"
            require(read_json(url, key)["totals"] is None and result["execution"]["exit_code"] == 0,
                    "a successful process without verified evidence was counted")
            require(result["collection"]["state"] == "incomplete" and spool.is_dir()
                    and named_worker(worker, store, job).id == container.id, "unacknowledged data was cleaned up")
            pin = next(row["data"] for row in store.records() if row["key"] == ["docker-retention:" + job["id"]])
            require("results.tar" not in pin["roles"], "the rejected archive was installed as verified evidence")
        verify_starts(store, job, started, 1, container.id)
        return {"error": code, "execution": result["execution"], "starts": 1, "spool_retained": True}
    finally:
        # Only the validation harness disposes of its deliberately rejected worker.
        owned = named_worker(worker, store, job)
        if owned is not None:
            worker.remove(owned)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep collection validation state outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    before = inventory()
    result = {"resume": resume(output / "resume", worker)}
    print("Passed disk exhaustion, restart, acknowledgement, retention, and recovery", flush=True)
    for fault in ("corrupt", "truncated", "missing", "missing-recipe"):
        result[fault] = rejected_transfer(output / fault, worker, fault)
        print(f"Rejected {fault} transfer and retained its spool", flush=True)
    require(before == inventory(), "the check changed the original Docker inventory")
    result["resources_restored"] = True
    (output / "receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
