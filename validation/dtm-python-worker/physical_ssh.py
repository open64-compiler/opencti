"""Opt-in detached recovery acceptance on a trusted physical SSH site."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import time
from http.client import HTTPConnection
from threading import Thread
from uuid import uuid4

from managed import Store, Entry, make_server, pack, packet, save
from direct import wrapper_packet
from p2 import wrappers
from cti.config import ResourcePolicy
from cti.dtm_containers import Endpoint
from cti.dtm_hosts import ARCH, Engine
from cti.dtm_linux import LinuxHost, Process
from cti.dtm_managed import allocation, collect, launch
from cti.dtm_worker import stage_group
from cti.native_catalog import resolve_plan
from cti.snapshots import archive_entries
from cti.worker_profiles import LIMITS, LinuxProfile


def install_proxy(directory, name, config):
    """Use a private PATH entry visible only to this qualification's subprocesses."""
    directory.mkdir(mode=0o700)
    proxy = directory / name
    shutil.copyfile(Path(__file__).with_name("physical_ssh_proxy.py"), proxy)
    proxy.chmod(0o700)
    save(directory / "proxy-config.json", {**config, "binary": shutil.which(name)})
    os.environ["PATH"] = str(directory) + os.pathsep + os.environ["PATH"]


def shell_packet(direct, delay, first_delay=2):
    entries = archive_entries(wrapper_packet() if direct else wrappers())
    entries["run.opt"] = Entry(0o644, b'export SELECTIONS="ScriptSuites/Check"\nexport DATA_MODE=\n')
    entries["groups/ScriptSuites/Check/Src/invoke"] = Entry(0o755,
        f'#!/bin/sh\nif [ "$1" = beta.txt ]; then sleep {delay}; else sleep {first_delay}; fi\ncat "$1"\n'.encode())
    return pack(entries)


def verify_detached(directory, mode, target, image, platform, probe, script):
    directory.mkdir(mode=0o700)
    store = Store.create(directory / "store")
    direct = mode == "direct"
    plan = resolve_plan(store, shell_packet(direct, 10), None if direct else image, native_only=True,
                        wrapper_platform=platform, linux_toolchain=probe["toolchain"] if direct else None,
                        resource_policy=ResourcePolicy({}))
    assert len(plan["tests"]) == 2 and plan["units"] == ["ScriptSuites/Check"]
    work = directory / "job"
    tasks = stage_group(store, plan["id"], "1", work)["tasks"]
    task = tasks["1"]
    generation = uuid4().hex
    if direct:
        profile = LinuxProfile(probe["toolchain"], platform, LIMITS)
        host = LinuxHost(profile, {"ssh": target["ssh"], "script": script, "host_id": probe["host_id"]})
        assert host.sample()["engine"] == probe["host_id"]
        endpoint = Process(host, "workstation", profile, mailbox=True)
        identity = {"process": endpoint.id, "linux_toolchain": profile.toolchain, "compiler": profile.compiler}
        proxy_config = {"mode": mode, "target": target["ssh"], "script": script, "owner": endpoint.owner}
    else:
        engine = Engine(image, target, platform=platform)
        assert engine.sample()["engine"] == target["engine"]
        endpoint = Endpoint(engine, "workstation", generation, mailbox=True)
        identity = {"container": endpoint.id, "worker_image": engine.image}
        proxy_config = {"mode": mode, "target": target["ssh"], "container": endpoint.id}
    original_path = os.environ["PATH"]
    try:
        task.update(identity="1:1:ScriptSuites/Check", machine="workstation", grant_generation=1,
                    endpoint={**identity, "worker_pid": endpoint.pid, "engine": endpoint.engine,
                              "image": None if direct else image, "platform": platform, "owner": endpoint.owner,
                              "program": endpoint.program, "mailbox": True, "offline_seconds": 45,
                              "endpoint_sha256": endpoint.endpoint})
        job = dict(tasks=tasks, group="1", plan=plan["id"], generation=generation, ticket=uuid4().hex)
        proxy_dir = directory / "proxy"
        install_proxy(proxy_dir, "ssh" if direct else "docker", proxy_config)
        task["dispatch"] = launch(work, "1", allocation(job, task), endpoint, 140)
        assert task["dispatch"] == 0, (work / "units/1/dispatch.log").read_text()
        receipt = collect(store, work, job, "1")
        assert len(receipt["attempts"]) == 2 and all(a["tag"] == "SuccessExec" for a in receipt["attempts"]), receipt
        count = len(store.records())
        assert collect(store, work, job, "1") == receipt and len(store.records()) == count
        transfer = json.loads((work / "units/1/transfer.json").read_bytes())
        fault = json.loads((proxy_dir / "fault.json").read_text())
        assert fault["dropped_acknowledgements"] == 1 and fault["denied_exchanges"] >= 3
        assert fault["finished_before_reconnect"] > fault["dropped_at"]
        assert transfer["reconnects"] >= 3 and len(transfer["cases"]) == 2
        report = {"mode": mode, "platform": platform, "worker": endpoint.id, "host_identity": endpoint.engine,
                  "plan": plan["id"], "reconnects": transfer["reconnects"], "fault": fault,
                  "attempts": receipt["attempts"], "transfer_sha256": receipt["transfer_sha256"],
                  "duplicate_collection_unchanged": True,
                  "cases": [{"attempt": c["attempt"], "host": c["host"], "started_ns": c["started_ns"],
                             "ended_ns": c["ended_ns"], "evidence": c["files"]["evidence.tar"]} for c in transfer["cases"]]}
    finally:
        os.environ["PATH"] = original_path
        endpoint.close()
    if direct:
        assert host.stopped(endpoint.owner)
    else:
        assert endpoint.worker.inspect(endpoint.name, endpoint.owner, endpoint.generation, endpoint.id) is None
    report["worker_release_confirmed"] = True
    save(directory / "report.json", report)
    print(mode, "two cases passed; detached worker finished during outage; reconnects", transfer["reconnects"], flush=True)


def verify_pool(directory, targets, scheduler, worker):
    """The unaffected local worker must complete while the actual SSH worker is disconnected."""
    directory.mkdir(mode=0o700)
    spool = directory / "pool"
    spool.mkdir(mode=0o700)
    store = Store.create(directory / "state")
    platform = targets["platform"]
    local = archive_entries(packet(platform, units=["Regression/First"]))
    src = "groups/Regression/First/Src/check.c"
    assert b"sleep(7);" in local[src].data
    local[src] = Entry(0o644, local[src].data.replace(b"sleep(7);", b"sleep(2);"))
    local_plan = resolve_plan(store, pack(local), worker, native_only=True, resource_policy=ResourcePolicy({}))
    remote_plan = resolve_plan(store, shell_packet(False, 18, first_delay=4), worker, native_only=True, wrapper_platform=platform,
                               resource_policy=ResourcePolicy({}))
    assert len(local_plan["tests"]) == 1 and len(remote_plan["tests"]) == 2
    config = {**targets, "scheduler_image": scheduler, "worker_image": worker, "offline_seconds": 60,
              "admin": {"actor": "operator", "token": secrets.token_urlsafe(32)},
              "client": {"actor": "remote-tester", "token": secrets.token_urlsafe(32)},
              "clients": [{"actor": "local-tester", "token": secrets.token_urlsafe(32)}]}
    save(spool / "config.json", config)
    (spool / "site.xml").write_text("<dTM>" + "".join(
        f"<machine><host>{name}</host><os>Linux</os><arch>{ARCH[platform]}</arch><cpus>1</cpus><service>native</service></machine>"
        for name in ("a", "b")) + "<pool><name>Default</name><host>a</host><host>b</host></pool>"
        "<pool><name>Local</name><host>a</host></pool><pool><name>Remote</name><host>b</host></pool></dTM>")
    proxy_dir = directory / "proxy"
    original_path = os.environ["PATH"]
    install_proxy(proxy_dir, "docker", {"mode": "docker", "target": targets["ssh_hosts"]["b"]["ssh"],
                  "container": "", "job_file": str(spool / "jobs.json"), "run_key": "remote-recover", "machine": "b"})
    try:
        with make_server(0, store.root, dtm_pool_root=spool) as server:
            port = server.server_address[1]
            Thread(target=server.serve_forever, daemon=True).start()

            def request(route="pools", body=None, token=config["admin"]["token"]):
                conn = HTTPConnection("127.0.0.1", port, timeout=90)
                try:
                    conn.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                                 None if body is None else json.dumps(body),
                                 {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                    response = conn.getresponse()
                    result = json.load(response)
                    assert response.status == 200, (route, response.status, result)
                    return result["data"]
                finally:
                    conn.close()

            def change(route, **values):
                return request(route, dict(values, revision=request()["revision"], operation=secrets.token_hex(12),
                                           reason="physical SSH recovery qualification"))

            try:
                for name in ("a", "b"):
                    change("capacity-grants", machine=name, slots=1, expires=0)
                    change("machines/" + name + "/enable")
                request("jobs", {"plan": remote_plan["id"], "run_key": "remote-recover", "pool": "Remote"},
                        config["client"]["token"])
                marker = proxy_dir / "fault.json"
                deadline = time.monotonic() + 60
                while not marker.exists():
                    assert time.monotonic() < deadline, "Remote worker did not stage its unit"
                    time.sleep(.2)
                request("jobs", {"plan": local_plan["id"], "run_key": "local-control", "pool": "Local"},
                        config["clients"][0]["token"])
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    jobs = {j["run_key"]: j for j in request()["jobs"]}
                    if all(jobs[k]["state"] == "completed" for k in ("local-control", "remote-recover")):
                        break
                    assert not any(j["state"] in ("failed", "incomplete", "unknown") for j in jobs.values()), jobs
                    time.sleep(.5)
                else:
                    raise AssertionError(jobs)
                local_job, remote_job = jobs["local-control"], jobs["remote-recover"]
                a, b = local_job["tasks"]["1"], remote_job["tasks"]["1"]
                fault = json.loads(marker.read_text())
                transfer = json.loads((spool / remote_job["ticket"] / "units/1/transfer.json").read_text())
                assert local_job["totals"] == [1, 1, 0] and remote_job["totals"] == [2, 2, 0]
                assert a["machine"] == "a" and b["machine"] == "b" and a["endpoint"]["engine"] != b["endpoint"]["engine"]
                assert b["endpoint"]["container"] == fault["worker"]
                assert fault["dropped_at"] < a["finished"] < fault["finished_before_reconnect"], (fault, a["finished"])
                assert transfer["reconnects"] >= 3 and fault["denied_exchanges"] >= 3
                assert len({case["attempt"] for case in transfer["cases"]}) == 2
                for name in ("a", "b"):
                    change("capacity-grants/" + name + "/revoke")
                deadline = time.monotonic() + 30
                while any(m["containers"] for m in request()["machines"].values()):
                    assert time.monotonic() < deadline, "Worker capacity was not released"
                    time.sleep(.5)
                save(directory / "report.json", {"local_completed_during_remote_outage": True,
                     "local_finished_at": a["finished"], "fault": fault, "reconnects": transfer["reconnects"],
                     "local": local_job, "remote": remote_job, "grants_and_workers_released": True})
                print("PASS local unit completed during remote outage; both remote results recovered; grants released", flush=True)
            finally:
                server.shutdown()
    finally:
        os.environ["PATH"] = original_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True, help="new private qualification directory")
    parser.add_argument("--targets", type=Path, required=True, help="preflighted two-machine Docker targets file")
    parser.add_argument("--scheduler", required=True, help="full local scheduler image ID")
    parser.add_argument("--worker", required=True, help="full local GCC image ID")
    parser.add_argument("--linux-probe", type=Path, required=True, help="measured direct Linux probe on the SSH worker")
    parser.add_argument("--linux-script", required=True, help="absolute installed dtm_process.py on the SSH worker")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled")
    targets = json.loads(args.targets.read_text())
    if set(targets) != {"platform", "local_hosts", "ssh_hosts"} or targets["local_hosts"] != ["a"] or set(targets["ssh_hosts"]) != {"b"}:
        parser.error("Require one local Docker engine a and one trusted SSH Docker engine b")
    platform = targets["platform"]
    target = targets["ssh_hosts"]["b"]
    probe = json.loads(args.linux_probe.read_text())
    assert platform == probe["platform"] and probe["compiler_arch"] == ARCH[platform]
    assert Engine(args.worker, platform=platform).sample()["engine"] != Engine(args.worker, target, platform=platform).sample()["engine"]
    base = args.directory.resolve()
    base.mkdir(mode=0o700)
    verify_detached(base / "native-ssh", "direct", target, args.worker, platform, probe, args.linux_script)
    verify_detached(base / "docker-ssh", "docker", target, args.worker, platform, probe, args.linux_script)
    verify_pool(base / "two-machine-pool", targets, args.scheduler, args.worker)


if __name__ == "__main__":
    main()
