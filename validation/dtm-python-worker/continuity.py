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


def run_controller(root, plan, queued_sibling):
    managed = Managed(root / "pool", Store(root / "store"))
    with managed.lock:
        for path, data in (("machines/a/enable", {}), ("capacity-grants", dict(machine="a", slots=1, expires=0))):
            managed.request(path, "admin", "admin", dict(revision=managed.inventory.state["revision"],
                            reason="crash test", operation=secrets.token_hex(12), **data))
        managed.submit(dict(plan=plan, run_key="recover", resume_unstarted=queued_sibling), "user")
    while not managed.error:
        time.sleep(.1)
    raise AssertionError(managed.error)


def check(root, docker, platform, ssh_target=None, *, queued_sibling=False):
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
    entries["groups/ScriptSuites/Check/Src/invoke"] = Entry(
        0o755, f'#!/bin/sh\nif [ "$1" = beta.txt ]; then sleep {12 if host else 6}; fi\ncat "$1"\n'.encode())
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
                    if any(r["kind"] == "attempt" and r["data"]["status"] == "passed" for r in records):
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
    parser.add_argument("--report", type=Path, help="write a new JSON recovery report")
    args = parser.parse_args()
    if args.child:
        run_controller(Path(args.child[0]), args.child[1], args.queued_sibling)
    else:
        if args.queued_sibling and not args.docker:
            parser.error("Use --queued-sibling with the local --docker fixture")
        if args.report and args.report.exists():
            parser.error("Use a new report path")
        with TemporaryDirectory() as temp:
            report = check(Path(temp).resolve(), args.docker, args.platform,
                           json.loads(args.ssh_target.read_text()) if args.ssh_target else None,
                           queued_sibling=args.queued_sibling)
        if args.report:
            save(args.report, report)
