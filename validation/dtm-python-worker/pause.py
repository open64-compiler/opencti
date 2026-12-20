"""Exercise cooperative CPU pauses on one local Docker grant with two real workers."""
import argparse
from contextlib import nullcontext
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

from managed import ROOT, ARCH, Entry, Store, make_server, pack, save
from p2 import wrappers
from cti.config import ResourcePolicy
from cti.native_catalog import resolve_plan
from cti.snapshots import archive_entries


def check(root, scheduler, worker, platform, mailbox, classic=None):
    store = Store.create(root / "store")
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    admin, owner, other = [secrets.token_urlsafe(32) for _ in range(3)]
    save(spool / "config.json", dict(scheduler_image=scheduler, worker_image=worker, backend="docker",
         **({"host_authority_file": str(root / "authority/hosts")} if classic else {}),
         local_hosts=["a"], platform=platform, resumable=mailbox, performance_hosts=["a"],
         admin=dict(actor="operator", token=admin), client=dict(actor="user", token=owner),
         clients=[dict(actor="peer", token=other)]))
    (spool / "site.xml").write_text(f"<dTM><machine><host>a</host><os>Linux</os><arch>{ARCH[platform]}</arch>"
                                    "<cpus>1</cpus><service>native</service></machine>"
                                    "<pool><name>Default</name><host>a</host></pool></dTM>")
    entries = archive_entries(wrappers())
    entries["run.opt"] = Entry(0o644, b'export SELECTIONS="ScriptSuites/Check"\nexport DATA_MODE=\n')
    entries["groups/ScriptSuites/Check/Src/invoke"] = Entry(
        0o755, b'#!/bin/sh\nif [ "$1" = alpha.txt ]; then sleep 5; fi\ncat "$1"\n')
    plan = resolve_plan(store, pack(entries), worker, native_only=True, wrapper_platform=platform,
                        resource_policy=ResourcePolicy({}))["id"]

    def request(path="pools", body=None, token=owner, status=200):
        conn = HTTPConnection("127.0.0.1", port, timeout=45)
        conn.request("GET" if body is None else "POST", "/v1/dtm/" + path, None if body is None else json.dumps(body),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        result = json.load(response)
        conn.close()
        assert response.status == status, (path, response.status, result)
        return result.get("data")

    def wait(key, predicate, token=owner):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            job = request("jobs/" + key, token=token)
            if predicate(job):
                return job
            assert job["state"] in ("queued", "running", "cancelling"), job
            time.sleep(.12)
        raise AssertionError(job)

    def start(key, token=owner):
        request("jobs", dict(plan=plan, run_key=key), token)
        job = wait(key, lambda j: j["state"] == "running", token)
        task = job["tasks"]["1"]
        assert task["endpoint"]["mailbox"] == mailbox
        return dict(identity=task["identity"], ticket=job["ticket"], sequence=1)

    def cli(action, key):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", ROOT / "dtm/bin/dtm.py", action, key, "1", "--dtm-port", str(port)],
            env={**os.environ, "OPENCTI_DTM_TOKEN": owner}, timeout=30))

    def pause(key):
        ref = start(key)
        route = "jobs/" + key + "/pause"
        request(route, ref, other, 404)
        request(route, dict(ref, ticket="wrong"), owner, 409)
        request(route, dict(ref, sequence=2), owner, 409)
        assert cli("pause", key)["state"] == "requested"
        assert request(route, ref)["sequence"] == 1
        paused = wait(key, lambda j: j["tasks"]["1"]["pause"]["state"] == "paused")
        assert paused["tasks"]["1"]["pause"]["completed"] == 1
        machine = request("machines/a")
        assert machine["active"] == 0 and machine["paused"] == machine["available"] == 1, machine
        return ref, paused["tasks"]["1"]["endpoint"]

    with make_server(0, store.root, dtm_pool_root=spool) as server:
        port = server.server_address[1]
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for path, data in (("machines/a/enable", {}), ("capacity-grants", dict(machine="a", slots=1, expires=0))):
                request(path, dict(revision=request()["revision"], reason="fixture", operation=secrets.token_hex(12),
                                   **data), admin)
            def mode(action):
                request("machines/a/" + action, dict(revision=request()["revision"], reason="transfer",
                                                     operation=secrets.token_hex(12)), admin)

            def ownership(expected):
                for _ in range(100):
                    state = request(token=admin)
                    if state["host_claims"]["a"] == expected:
                        return state["machines"]["a"]
                    time.sleep(.1)
                raise AssertionError((expected, state["host_claims"]))

            if classic:
                assert "host_claims" not in request()
                machine = ownership("Classic benchmark")
                assert machine["available"] == 0 and not machine["containers"]
                request("jobs", dict(plan=plan, run_key="waiting"))
                time.sleep(1.2)
                assert request("jobs/waiting")["state"] == "queued"
                request("reservations", dict(operation="early", machine="a", wait_seconds=30,
                                             duration_seconds=30, reason="blocked"), status=409)
                classic("release", "released")
                ownership("Managed")
                classic("reserve", "busy")
                assert wait("waiting", lambda j: j["state"] == "completed")["totals"] == [2, 2, 0]
                print("PASS Classic performance lock blocked managed placement until release", flush=True)
            ref, endpoint = pause("first")
            if classic:
                mode("drain")
                time.sleep(1.3)
                assert ownership("Managed draining")["paused"] == 1
                classic("reserve", "busy")
                mode("enable")
            peer = start("other", other)
            machine = request("machines/a")
            assert machine["active"] == machine["paused"] == 1 and machine["available"] == 0
            request("scheduler/handover", dict(scheduler=request()["scheduler"], reason="paused handover"), admin)
            assert request("machines/a")["paused"] == 1
            if classic:
                classic("reserve", "busy")
            request("jobs/first/resume", ref, other, 404)
            assert cli("resume", "first")["state"] == "resuming"
            done = wait("other", lambda j: j["state"] == "completed", other)
            assert done["ticket"] == peer["ticket"] and done["totals"] == [2, 2, 0]
            second = done["tasks"]["1"]
            assert endpoint["container"] != second["endpoint"]["container"]
            job = wait("first", lambda j: j["state"] == "completed")
            first = job["tasks"]["1"]
            assert first["endpoint"] == endpoint and job["totals"] == [2, 2, 0]
            assert first["pause"]["state"] == "resumed"
            assert request("jobs/first/resume", ref) == first["pause"]
            def cases(key):
                return json.loads((spool / key["ticket"] / "units/1/transfer.json").read_bytes())["cases"]
            before, after = cases(ref)
            guest = cases(peer)
            assert before["ended_ns"] < guest[0]["started_ns"] < guest[1]["ended_ns"] < after["started_ns"]
            print("PASS one slot, two containers, no overlapping cases, handover and verified resume", flush=True)

            ref, _ = pause("held")
            lease = request("reservations", dict(operation="hold", machine="a", wait_seconds=60, duration_seconds=90,
                                                 reason="benchmark", task=dict(run_key="held", ticket=ref["ticket"],
                                                                              identity=ref["identity"])))
            assert lease["state"] == "active", lease
            request("jobs/held/resume", ref)
            time.sleep(.5)
            assert request("jobs/held")["tasks"]["1"]["pause"]["state"] == "resuming"
            request("reservations/hold/release", {})
            assert wait("held", lambda j: j["state"] == "completed")["totals"] == [2, 2, 0]
            print("PASS exclusive benchmark blocked resume until release", flush=True)

            ref, _ = pause("stop")
            request("jobs/stop/cancel", {})
            stopped = wait("stop", lambda j: j["state"] == "cancelled")
            task = stopped["tasks"]["1"]
            assert [a["status"] for a in task["attempts"]] == ["passed", "cancelled"], task
            assert len(cases(ref)) == 1 and request("machines/a")["inactive"] == 0
            print("PASS cancellation preserved the first verdict and skipped the second case", flush=True)
            if os.getenv("DTM_TEST_BROWSER"):
                subprocess.run(["node", Path(__file__).with_name("pause.mjs"), str(port), plan,
                                "shared" if classic else "ordinary"], input=admin if classic else owner, text=True, timeout=90, check=True)
            if classic:
                classic("units", None)
                time.sleep(1)
                assert ownership("Managed")["available"] == 1
                mode("drain")
                ownership("Classic")
                mode("enable")
                assert request("machines/a")["available"] == 0
                classic(None, "finished")
                assert ownership("Managed")["available"] == 1
                mode("disable")
                ownership("Free")
                classic("reserve", "acquired")
                classic("release", "released")
                print("PASS Classic CPU dispatch, both aliases, reacquisition and final return", flush=True)
            return dict(shared=bool(classic), mailbox=mailbox, slots=1, distinct_containers=2, totals=[job["totals"], done["totals"]],
                        transfer_digests=[t["transfer_sha256"] for t in (first, second)],
                        verified_case_order=True, handover=True, exclusive_hold=True, cancellation=["passed", "cancelled"],
                        browser=bool(os.getenv("DTM_TEST_BROWSER")))
        finally:
            server.shutdown()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scheduler")
    parser.add_argument("worker")
    parser.add_argument("--platform", default="linux/arm64", choices=["linux/arm64", "linux/amd64"])
    parser.add_argument("--mailbox", action="store_true")
    parser.add_argument("--shared", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        if args.shared:
            from shared import classic
        root = Path(tmp).resolve()
        with classic(root, args.scheduler) if args.shared else nullcontext() as peer:
            result = check(root, args.scheduler, args.worker, args.platform, args.mailbox, peer)
    if args.report:
        with args.report.open("x") as stream:
            json.dump(result, stream, indent=2)
