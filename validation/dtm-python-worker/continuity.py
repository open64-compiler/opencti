"""Crash only the fixture's private controller session and recover its detached worker."""
import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from managed import ROOT, Store, Entry, pack, save
from direct import wrapper_packet
from p2 import wrappers
from cti.snapshots import archive_entries
from cti.config import ResourcePolicy
from cti.dtm_hosts import ARCH
from cti.dtm_linux import LinuxHost
from cti.dtm_managed import Managed, collect
from cti.native_catalog import resolve_plan
from cti.worker_profiles import LinuxProfile, LIMITS


def run_controller(root, plan, queued_sibling, lose_worker):
    managed = Managed(root / "pool", Store(root / "store"))
    with managed.lock:
        for path, data in (("machines/a/enable", {}), ("capacity-grants", dict(machine="a", slots=1, expires=0))):
            managed.request(path, "admin", "admin", dict(revision=managed.inventory.state["revision"],
                            reason="crash test", operation=secrets.token_hex(12), **data))
        managed.submit(dict(plan=plan, run_key="recover", resume_unstarted=queued_sibling, retry_lost=lose_worker), "user")
    while not managed.error:
        time.sleep(.1)
    raise AssertionError(managed.error)


def check(root, docker, platform, ssh_target=None, *, queued_sibling=False, lose_worker=False, after_verdict=False):
    assert not lose_worker or (queued_sibling and docker and not ssh_target)
    store = Store.create(root / "store")
    host = None
    if docker:
        scheduler, image = docker
        config = dict(backend="docker", scheduler_image=scheduler, worker_image=image, local_hosts=["a"])
        entries = archive_entries(wrappers())
    elif ssh_target is not None:
        assert set(ssh_target) == {"platform", "linux_toolchain", "linux_hosts"}
        assert set(ssh_target["linux_hosts"]) == {"a"}
        spec = ssh_target["linux_hosts"]["a"]
        assert set(spec) == {"host_id", "ssh", "script"}
        platform = ssh_target["platform"]
        profile = LinuxProfile(ssh_target["linux_toolchain"], platform, LIMITS)
        host = LinuxHost(profile, spec)
        assert host.sample()["engine"] == spec["host_id"]
        config = dict(backend="linux", linux_hosts=ssh_target["linux_hosts"], linux_toolchain=profile.toolchain)
        entries = archive_entries(wrapper_packet())
    else:
        probe = json.loads(subprocess.check_output(
            ["/usr/bin/python3", "-I", "-B", ROOT / "cti/dtm_process.py", "probe"]))
        platform = probe["platform"]
        config = dict(linux_hosts={"a": {"host_id": probe["host_id"]}}, linux_toolchain=probe["toolchain"])
        entries = archive_entries(wrapper_packet())
    entries["run.opt"] = Entry(0o644, b'export SELECTIONS="ScriptSuites/Check"\nexport DATA_MODE=\n')
    if queued_sibling:
        # Keep the first unit in flight with the second waiting on its only slot.
        for path, entry in list(entries.items()):
            if path.startswith("groups/ScriptSuites/Check/"):
                entries[path.replace("/Check/", "/Next/")] = entry
        entries["run.opt"] = Entry(0o644, b'export SELECTIONS="ScriptSuites/Check ScriptSuites/Next"\nexport DATA_MODE=\n')
    delayed = "alpha" if lose_worker and not after_verdict else "beta"
    entries["groups/ScriptSuites/Check/Src/invoke"] = Entry(
        0o755, f'#!/bin/sh\nif [ "$1" = {delayed}.txt ]; then sleep {12 if host or lose_worker else 6}; fi\ncat "$1"\n'.encode())
    plan = resolve_plan(store, pack(entries), config.get("worker_image"), native_only=True, wrapper_platform=platform,
                        linux_toolchain=config.get("linux_toolchain"), resource_policy=ResourcePolicy({}))
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    save(spool / "config.json", dict(config, platform=platform, approved_plans=[plan["id"]], offline_seconds=60,
         admin=dict(actor="admin", token=secrets.token_urlsafe(32)), client=dict(actor="user", token=secrets.token_urlsafe(32))))
    (spool / "site.xml").write_text(f"<dTM><machine><host>a</host><os>Linux</os><arch>{ARCH[platform]}</arch>"
                                    "<cpus>1</cpus><service>native</service></machine>"
                                    "<pool><name>Default</name><host>a</host></pool></dTM>")
    command = [sys.executable, "-B", __file__, "--child", str(root), plan["id"]]
    if queued_sibling:
        command.append("--queued-sibling")
    if lose_worker:
        command.append("--lose-worker")
    child = subprocess.Popen(command, start_new_session=True)
    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            assert child.poll() is None
            paths = list(spool.glob("*/units/1/phase.json"))
            if paths:
                phase = json.loads(paths[0].read_bytes())
                if phase["phase"] == "run" and phase["state"] == "running":
                    records = Store(paths[0].parent / "state").records()
                    passed = any(r["kind"] == "attempt" and r["data"]["status"] == "passed" for r in records)
                    if (lose_worker and not after_verdict) or passed:
                        break
            time.sleep(.05)
        else:
            raise AssertionError("No running phase")
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()
    job = json.loads((spool / "jobs.json").read_bytes())["recover"]
    endpoint = job["tasks"]["1"]["endpoint"]
    if queued_sibling:
        sibling = job["tasks"]["2"]
        assert sibling["state"] == "queued" and "endpoint" not in sibling
    if lose_worker:
        # Only the disposable endpoint matching this run can be interrupted.
        info, = json.loads(subprocess.check_output(["docker", "inspect", endpoint["container"]]))
        assert info["Name"] == "/opencti-dtm-unit-" + endpoint["owner"]
        assert info["Config"]["Labels"]["org.opencti.local-store"] == job["generation"]
        subprocess.run(["docker", "kill", endpoint["container"]], check=True, capture_output=True)
        if after_verdict:
            return verify_partial(spool, store, job)
        return verify_mixed(spool, store, job, sibling)
    worker = Path("/tmp/opencti-dtm-" + endpoint["owner"])
    until = time.monotonic() + 20
    def finished():
        if host:
            return host.call("status", endpoint["owner"]).strip() == b"finished"
        if not docker:
            return (worker / "finished").exists()
        probe = """from pathlib import Path
import json
headers = [json.loads(p.open('rb').readline()) for p in Path('/tmp/dtm-channel').glob('1.*.out')]
raise SystemExit(0 if any(h['kind'] == 'finished' for h in headers) else 1)
"""
        return subprocess.run(["docker", "exec", endpoint["container"], "/usr/bin/python3", "-c", probe]).returncode == 0

    while not finished():
        assert time.monotonic() < until, "Worker did not survive controller loss"
        time.sleep(.1)
    directory = spool / job["ticket"] / "units/1"
    assert not (directory / "returned.json").exists()
    for iteration in range(2):
        controller = Managed(spool, store)
        try:
            until = time.monotonic() + 35
            while time.monotonic() < until:
                with controller.lock:
                    done = controller.jobs["recover"]
                    if done["state"] == "completed":
                        break
                    assert not controller.error, controller.error
                time.sleep(.2)
            else:
                print((directory / "dispatch.log").read_text() if (directory / "dispatch.log").exists() else done)
                raise AssertionError("Missing recovered result")
            assert done["totals"] == ([4, 4, 0] if queued_sibling else [2, 2, 0])
            assert done["tasks"]["1"]["endpoint"] == endpoint
            if queued_sibling:
                assert done["queue_restores"] == 1 and done["ticket"] == job["ticket"]
                assert done["tasks"]["1"]["generation"] == job["generation"]
                assert done["tasks"]["2"]["identity"] == sibling["identity"]
                assert done["tasks"]["2"]["run_key"] == sibling["run_key"]
                before = len(store.records())
                for tid in ("1", "2"):
                    collect(store, spool / done["ticket"], done, tid)
                assert before == len(store.records())
            assert (directory / "ack.json").is_file()
            if docker:
                assert subprocess.run(["docker", "inspect", endpoint["container"]], capture_output=True).returncode
            elif host:
                assert host.stopped(endpoint["owner"])
            else:
                assert not worker.exists()
            attempts = {r["key"][2] for r in store.records() if r["kind"] == "attempt"}
            expected = ("Check", "Next") if queued_sibling else ("Check",)
            assert attempts == {f"ScriptSuites/{unit}/{name}.txt" for unit in expected for name in ("alpha", "beta")}
            if iteration:
                assert count == len(store.records())
            count = len(store.records())
        finally:
            controller.close()
    if queued_sibling:
        print("PASS restored the unstarted sibling once after recovering the running unit")
    print("PASS worker survived controller, JVM and collector loss. Recovered original evidence once.")
    return {"endpoint": endpoint, "totals": done["totals"], "original_assignment_recovered": True,
            "finished_without_controller": True, "duplicate_restart_unchanged": True,
            "worker_release_confirmed": True, "record_count": count,
            "attempts": done["tasks"]["1"]["attempts"], "transfer_sha256": done["tasks"]["1"]["transfer_sha256"]}


def verify_partial(spool, store, original):
    """Partial results must stay with the original unit for operator review."""
    state = Store(spool / original["ticket"] / "units/1/state")
    count = len(state.records())
    for _ in range(2):
        controller = Managed(spool, store)
        try:
            with controller.lock:
                assert list(controller.jobs) == ["recover"]
                job = controller.jobs["recover"]
                assert job["state"] == "incomplete" and not job.get("retry_pending"), job
                assert not job.get("queue_restores") and not job.get("retry_key")
                assert not job["tasks"]["1"].get("worker_lost")
                assert "endpoint" not in job["tasks"]["2"]
                assert len(state.records()) == count
                assert not any(r["kind"] == "attempt" for r in store.records())
        finally:
            controller.close()
    print("PASS saved verdict blocked automatic retry and queue restoration across two restarts.")
    return dict(state="incomplete", queue_restores=0, automatic_retries=0, partial_journal_preserved=True)


def verify_mixed(spool, store, original, sibling):
    from cti.dtm_campaign import campaign
    for iteration in range(2):
        controller = Managed(spool, store)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                with controller.lock:
                    assert not controller.error, controller.error
                    parent = controller.jobs["recover"]
                    summary = campaign(controller.jobs, parent)
                    if summary["state"] == "completed":
                        break
                    assert summary["state"] not in ("incomplete", "cancelled"), summary
                time.sleep(.2)
            else:
                raise AssertionError(summary)
            assert summary["totals"] == [4, 4, 0] and len(summary["jobs"]) == 2
            assert parent["queue_restores"] == 1 and parent["ticket"] == original["ticket"]
            lost, restored = parent["tasks"]["1"], parent["tasks"]["2"]
            assert lost["worker_lost"] and lost["generation"] == original["generation"]
            assert restored["state"] == "completed" and restored["run_key"] == sibling["run_key"]
            assert restored["identity"] == sibling["identity"]
            child = controller.jobs[parent["retry_key"]]
            assert list(child["tasks"]) == ["1"]
            replacement = child["tasks"]["1"]
            assert replacement["unit"] == lost["unit"] and replacement["run_key"] != lost["run_key"]
            assert replacement["endpoint"]["container"] != lost["endpoint"]["container"]
            assert replacement["started"] >= restored["finished"]
            for job, tid in ((parent, "2"), (child, "1")):
                collect(store, spool / job["ticket"], job, tid)
            if iteration:
                assert before == summary and count == len(store.records())
            before, count = summary, len(store.records())
        finally:
            controller.close()
    print("PASS controller and worker lost together. Restored queued sibling once and retried only the lost unit.")
    return dict(totals=summary["totals"], queue_restores=parent["queue_restores"], attempts=len(summary["jobs"]),
                restored_identity=True, duplicate_restart_unchanged=True, retried_units=[replacement["unit"]],
                transfers=[t["transfer_sha256"] for t in (restored, replacement)])


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", nargs=2, help=argparse.SUPPRESS)
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--docker", nargs=2, metavar=("SCHEDULER", "WORKER"))
    backend.add_argument("--ssh-target", type=Path, help="trusted single-worker native Linux targets JSON")
    parser.add_argument("--platform", default="linux/arm64", choices=["linux/arm64", "linux/amd64"])
    parser.add_argument("--queued-sibling", action="store_true", help="also restore a queued local Docker unit")
    parser.add_argument("--lose-worker", action="store_true", help="stop the first local Docker worker after controller loss")
    parser.add_argument("--after-verdict", action="store_true", help="stop the worker after the first saved verdict")
    parser.add_argument("--report", type=Path, help="write a new JSON recovery report")
    args = parser.parse_args()
    if args.after_verdict and not args.lose_worker:
        parser.error("--after-verdict requires --lose-worker")
    if args.lose_worker and not args.queued_sibling:
        parser.error("--lose-worker requires --queued-sibling with local Docker")
    if args.child:
        run_controller(Path(args.child[0]), args.child[1], args.queued_sibling, args.lose_worker)
    else:
        if args.queued_sibling and not args.docker:
            parser.error("Use --queued-sibling with the local --docker fixture")
        if args.report and args.report.exists():
            parser.error("Use a new report path")
        with TemporaryDirectory() as temp:
            report = check(Path(temp).resolve(), args.docker, args.platform,
                           json.loads(args.ssh_target.read_text()) if args.ssh_target else None,
                           queued_sibling=args.queued_sibling, lose_worker=args.lose_worker,
                           after_verdict=args.after_verdict)
        if args.report:
            save(args.report, report)
