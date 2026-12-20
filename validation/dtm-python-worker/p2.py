"""Disposable managed P2 acceptance using real local containers and a replacement JVM."""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

from managed import ROOT, Store, Entry, pack, packet, save, make_server, ARCH


def wrappers():
    app = "groups/Applications/Build/"
    scripts = "groups/ScriptSuites/Check/"
    return pack({
        "run.opt": Entry(0o644, b'export SELECTIONS="Applications/Build ScriptSuites/Check"\n'
                         b'export DATA_MODE=\nexport MASTER_FILE_PATH="../Masters"\n'),
        app + "tmconfig": Entry(0o644, b"UNIT_DRIVER=application.pl\n"),
        app + "Src/Makefile": Entry(0o644, b"compile:\n\t/usr/bin/gcc hello.c -o hello\n"
                                    b"validate:\n\t./hello >actual && cmp actual expected && : >compare.results\n"),
        app + "Src/expected": Entry(0o644, b"hello\n"),
        app + "Src/hello.c": Entry(0o644, b'#include <stdio.h>\nint main(void){puts("hello");return 0;}\n'),
        scripts + "tmconfig": Entry(0o644, b"UNIT_DRIVER=script-driver.pl\nSCRIPT_TEST_INVOKER=./invoke\n"
                                     b"SCRIPT_TEST_COLLECTION_HOOK=/tmp/opencti/input/dependencies/collect.sh\n"
                                     b"OUTPUT_COMPARE=true\nRUN_TESTS_PAD_OUTPUT=false\nRUN_TESTS_CHECK_EXIT=true\n"),
        "dependencies/collect.sh": Entry(0o755, b"#!/bin/sh\necho alpha.txt\necho beta.txt\n"),
        scripts + "Src/invoke": Entry(0o755, b'#!/bin/sh\ncat "$1"\n'),
        **{scripts + path: Entry(0o644, name.encode() + b"\n")
           for name in ("alpha", "beta") for path in ("Src/" + name + ".txt", "Masters/" + name + ".out")},
    })


def interrupt_script_unit(root):
    """Lose the initial acknowledgement, then deny all exchanges until both cases finish."""
    proxy = root / "docker"
    proxy.write_text(f"""#!{sys.executable} -B
import os, subprocess, sys
from pathlib import Path
binary = {shutil.which('docker')!r}
args = sys.argv[1:]
if args[:2] == ["exec", "-i"] and "dtm-channel" in " ".join(args) and args[-3] == "1":
    data = sys.stdin.buffer.read()
    marker = Path({str(root / "disconnected")!r})
    if data and not marker.exists() and b"ScriptSuites/Check" in data.splitlines()[0]:
        subprocess.run([binary, *args], input=data, stdout=subprocess.PIPE, check=True)
        marker.write_text(args[2])
        sys.exit(1)
    if marker.exists() and marker.read_text() == args[2] and not marker.with_suffix(".online").exists():
        sys.exit(1)
    sys.exit(subprocess.run([binary, *args], input=data).returncode)
os.execv(binary, [binary, *args])
""")
    proxy.chmod(0o700)
    os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]


def check(root, scheduler, worker, platform="linux/arm64", shared=False):
    interrupt_script_unit(root)
    store = Store.create(root / "submitter")
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    extra = secrets.token_urlsafe(32)
    authority = spool / "authority.txt"
    authority.write_text("classic legacy\n" + ("shared" if shared else "managed") + " a b\n")
    if shared:
        owner_marker = spool / "authority.txt.claims" / "a"
        owner_marker.parent.mkdir(mode=0o700)
    save(spool / "config.json", {"host_authority_file": str(authority),
         "scheduler_image": scheduler, "worker_image": worker,
         "platform": platform, "local_hosts": ["a", "b"], "offline_seconds": 45,
         "reservation_mail": {"tester": "tester@example.invalid"},
         "clients": [{"actor": "second", "token": extra}],
         "admin": {"actor": "operator", "token": admin}, "client": {"actor": "tester", "token": client}})
    hosts = "".join(f"<machine><host>{host}</host><os>Linux</os><arch>{ARCH[platform]}</arch>"
                    "<cpus>1</cpus><service>native</service></machine>" for host in ("a", "b"))
    (spool / "site.xml").write_text(f"<dTM>{hosts}<pool><name>Default</name><host>a</host><host>b</host></pool>\n"
                                    "<pool><name>Performance</name><host>a</host></pool></dTM>")
    archive = root / "input.tar"
    archive.write_bytes(packet(platform))
    config = root / "local.json"
    save(config, {})
    tm = [sys.executable, "-B", ROOT / "bin/TM.py", "--state-dir", store.root, "--config", config]
    plan = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--image", worker]))["plan_id"]

    def request(route="pools", body=None, token=admin, status=200):
        connection = HTTPConnection("127.0.0.1", port, timeout=45)
        connection.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                           None if body is None else json.dumps(body),
                           {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.load(response)
        connection.close()
        assert response.status == status, (route, response.status, result)
        return result.get("data")

    def change(route, **data):
        fields = {"revision": request()["revision"], "reason": "fixture", "operation": secrets.token_hex(12), **data}
        result = request(route, fields)
        assert request(route, fields) == result
        return fields

    def wait_for(route, predicate):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if route.startswith("jobs/") and not any(j["run_key"] == route[5:] for j in request()["jobs"]):
                time.sleep(.15)
                continue
            job = request(route)
            if route.startswith("jobs/") and job["state"] in ("failed", "incomplete", "unknown"):
                raise AssertionError(job)
            if predicate(job):
                return job
            time.sleep(.15)
        raise AssertionError("Timed out waiting for " + route)

    def reserve(key, duration=60, wait=60):
        return request("reservations", {"operation": key, "machine": "a", "wait_seconds": wait,
                       "duration_seconds": duration, "reason": "timed benchmark"}, client)

    for iteration in range(3):
        with make_server(0, store.root, dtm_pool_root=spool) as server:
            port = server.server_address[1]
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                assert request()["host_authority"] == {"a": "a", "b": "a"}
                assert "host_authority" not in request(token=client)
                if shared and iteration:
                    assert request()["host_claims"] == {"a": "Managed", "b": "Managed"}
                    assert owner_marker.read_bytes() == original_claim
                    print("PASS original shared claim across controller restart", iteration, flush=True)
                if iteration == 2:
                    assert request("jobs/restart-queue") == resumed
                    assert request("jobs/manual-queue")["state"] == "incomplete"
                    print("PASS repeated restart preserved completed results and manual retry", flush=True)
                    break
                if iteration:
                    assert request("jobs/test") == final
                    assert request("reservations")[-1]["state"] == "active"
                    assert request("machines/b")["available"] == 0
                    current = request("jobs/restart-queue")
                    assert current["state"] == "queued" and current["queue_restores"] == 1, current
                    assert current["ticket"] == queued["ticket"] and current["tasks"] == queued["tasks"]
                    assert current["generation"] != queued["generation"]
                    manual = request("jobs/manual-queue")
                    assert manual["state"] == "incomplete" and all(t.get("retryable") for t in manual["tasks"].values())
                    assert request("machines/a")["inactive"] == 1
                    keep_env["OPENCTI_DTM_PORT"] = str(port)
                    repeated = json.loads(subprocess.check_output(keep, env=keep_env))
                    assert repeated["inactive_since"] == inactive["inactive_since"]
                    assert subprocess.check_output([*release, "--operation", "restart"], env=keep_env).strip() == b"Machine released: a"
                    assert request("machines/a")["inactive"] == 0
                    assert wait_for("jobs/retain", lambda j: j["state"] == "completed")["totals"] == [2, 1, 1]
                    print("PASS inactive reservation survived restart and released from the original task CLI", flush=True)
                    resumed = wait_for("jobs/restart-queue", lambda j: j["state"] == "completed")
                    assert resumed["totals"] == [2, 1, 1], resumed
                    assert request("jobs", retry_body, client) == resumed
                    print("PASS opt-in queue restoration with original identities under an existing hold", flush=True)
                    continue
                for host in ("a", "b"):
                    change("machines/" + host + "/enable")
                change("capacity-grants", machine="a", slots=1, expires=0)
                if shared:
                    original_claim = owner_marker.read_bytes()
                    assert original_claim.startswith(b"managed ")
                request("jobs", {"plan": plan, "run_key": "test", "pool": "Default"}, client)
                first = wait_for("jobs/test", lambda j: any(t["state"] == "running" for t in j["tasks"].values()))
                active = next(t for t in first["tasks"].values() if t["state"] == "running")
                hold = reserve("benchmark")
                assert reserve("withdraw")["state"] == "waiting"
                assert request("reservations/withdraw/release", {}, client)["state"] == "released"
                assert hold["state"] == "waiting" and hold["profiles"] == ["a", "b"], hold
                assert reserve("benchmark") == hold
                request("capacity-grants/b/renew", {"revision": request()["revision"], "reason": "blocked",
                        "operation": "blocked", "slots": 1, "expires": 0}, status=409)
                body = {"scheduler": request()["scheduler"], "reason": "maintenance"}
                request("scheduler/handover", body, client, 403)
                with patch("cti.dtm_handover.restore_group", side_effect=OSError("fixture rollback")):
                    request("scheduler/handover", body, status=503)
                assert request()["scheduler"] == body["scheduler"]
                receipt = request("scheduler/handover", body)
                assert receipt == request("scheduler/handover", body)
                request("scheduler/handover", dict(body, reason="conflicting retry"), status=409)
                assert receipt["groups"] == 1 and receipt["scheduler"] != body["scheduler"]
                current = request("jobs/test")
                assert current["ticket"] == first["ticket"]
                assert active["endpoint"] in [t.get("endpoint") for t in current["tasks"].values()]
                wait_for("reservations", lambda rows: rows[0]["state"] == "active")
                assert sum(t["state"] == "queued" for t in request("jobs/test")["tasks"].values()) == 1
                assert request("reservations", token=extra) == []
                request("reservations/benchmark/release", {}, extra, 404)
                assert reserve("timeout", wait=1)["state"] == "waiting"
                wait_for("reservations", lambda rows: rows[-1]["state"] == "timed_out")
                assert reserve("expires", duration=1)["state"] == "waiting"
                request("reservations/benchmark/release", {}, client)
                wait_for("reservations", lambda rows: rows[-1]["state"] == "expired")
                final = wait_for("jobs/test", lambda j: j.get("totals") is not None)
                assert final["totals"] == [2, 1, 1], final
                print("PASS handover, ownership, alias fencing, FIFO, wait and lease expiry", flush=True)
                archive.write_bytes(wrappers())
                wrapped = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--image", worker,
                                                               "--wrapper-platform", platform]))["plan_id"]
                change("capacity-grants", machine="b", slots=1, expires=0)
                request("jobs", {"plan": wrapped, "run_key": "wrapped", "pool": "Default"}, client)
                marker = root / "disconnected"
                working = wait_for("jobs/wrapped", lambda j: marker.exists())
                identifier = marker.read_text()
                tid, script = next((k, t) for k, t in working["tasks"].items() if t["unit"] == "ScriptSuites/Check")
                assert script["endpoint"]["container"] == identifier
                time.sleep(3)
                probe = """from pathlib import Path
import json
headers = [json.loads(p.open("rb").readline()) for p in Path("/tmp/dtm-channel").glob("1.*.out")]
assert len({h["case"] for h in headers if h["kind"] == "returned"}) == 2
assert sum(h["kind"] == "finished" for h in headers) == 1
"""
                subprocess.run(["docker", "exec", identifier, "/usr/bin/python3", "-c", probe], check=True)
                assert request("jobs/wrapped")["tasks"][tid]["state"] == "running"
                marker.with_suffix(".online").touch()
                done = wait_for("jobs/wrapped", lambda j: j.get("totals") is not None)
                assert done["totals"] == [3, 3, 0] and done["drivers"] == ["application", "script"], done
                work = spool / done["ticket"]
                transfer = json.loads((work / "units" / tid / "transfer.json").read_bytes())
                assert transfer["reconnects"] >= 3 and len(transfer["cases"]) == 2
                from cti.dtm_managed import collect
                count = len(store.records())
                collect(store, work, done, tid)
                assert len(store.records()) == count
                print("PASS disconnected completion, verified reconnect and duplicate collection", flush=True)
                print("PASS application and script execution", flush=True)
                if os.getenv("DTM_TEST_BROWSER"):
                    subprocess.run(["node", Path(__file__).with_name("browser.mjs"), str(port)], input=admin,
                                   text=True, check=True, timeout=110, env={**os.environ, "DTM_TEST_P2": plan})
                    assert wait_for("jobs/browser-inactive", lambda j: j["state"] == "completed")["totals"] == [2, 1, 1]
                request("jobs", {"plan": plan, "run_key": "cancel-p2", "pool": "Default"}, client)
                running = wait_for("jobs/cancel-p2", lambda j: all(t["state"] == "running" for t in j["tasks"].values()))
                assert int(running["group"]) > int(done["group"])
                request("scheduler/handover", {"scheduler": request()["scheduler"], "reason": "two active units"})
                request("jobs/cancel-p2/cancel", {}, client)
                cancelled = wait_for("jobs/cancel-p2", lambda j: j["state"] == "cancelled")
                assert cancelled["totals"] is None and any(a["status"] == "cancelled"
                       for t in cancelled["tasks"].values() for a in t.get("attempts", [])), cancelled
                print("PASS cancellation after rejoining two active workers", flush=True)
                env = {**os.environ, "OPENCTI_DTM_TOKEN": client, "OPENCTI_DTM_PORT": str(port)}
                get = [sys.executable, "-B", ROOT / "dtm/bin/getlock.py", "b,a", "-locktime", "1",
                       "-waittime", "1", "-info", "Classic client", "--operation", "classic-benchmark"]
                release = [sys.executable, "-B", ROOT / "dtm/bin/releaselock.py", "a"]
                assert subprocess.check_output(get, env=env).strip() == b"a"
                row = json.loads(subprocess.check_output([*get, "-reserve"], env=env))
                assert row["state"] == "active" and row["owner"] == "tester" and row["duration_seconds"] == 60
                assert request("machines/b")["available"] == 0
                assert subprocess.run(release, env={**env, "OPENCTI_DTM_TOKEN": extra}, capture_output=True).returncode
                assert subprocess.check_output(release, env=env).strip() == b"Machine released: a"
                assert request("reservations")[-1]["state"] == "released"
                print("PASS Classic lock clients and managed queue share one reservation", flush=True)
                change("policies/tester", priority=3, max_priority=12, slots=2, pools=["Default"], default_pool="Default")
                assert reserve("gate")["priority"] == 3
                low = dict(operation="first", machine="a", reason="low", wait_seconds=60, duration_seconds=60, priority=1)
                request("reservations", dict(low, priority=13), client, 403)
                assert request("reservations", low, client)["state"] == "waiting"
                request("reservations", dict(low, priority=2), client, 409)
                request("reservations", dict(low, operation="second"), client)
                urgent = json.loads(subprocess.check_output(
                    [*get[:-1], "urgent", "-priority", "12", "-reserve"], env=env))
                assert urgent["state"] == "waiting" and urgent["priority"] == 12
                for key, expected in [("gate", "urgent"), ("urgent", "first"), ("first", "second")]:
                    request(f"reservations/{key}/release", {}, client)
                    assert [r["operation"] for r in request("reservations") if r["state"] == "active"] == [expected]
                request("reservations/second/release", {}, client)
                outbox = spool / "reservation-mail"
                for event in ("active", "released"):
                    mail = outbox / f"urgent-{event}.eml"
                    assert "To: tester@example.invalid" in mail.read_text() and mail.stat().st_mode & 0o777 == 0o600
                assert request(token=client)["reservation_mail_enabled"] and not request(token=extra)["reservation_mail_enabled"]
                assert "tester@example.invalid" not in json.dumps(request(token=client))
                print("PASS priority ceiling, non-preemption, FIFO ties and private mail outbox", flush=True)

                change("machines/b/drain")
                request("jobs", {"plan": plan, "run_key": "upgrade", "priority": 7}, client)
                running = wait_for("jobs/upgrade", lambda j: j["state"] == "running")
                tid, task = next((k, t) for k, t in running["tasks"].items() if t["state"] == "running")
                assert task["machine"] == "a"
                ref = dict(run_key="upgrade", ticket=running["ticket"], identity=task["identity"])
                attempt = dict(operation="wrong", machine="a", reason="upgrade", wait_seconds=30, duration_seconds=60)
                request("reservations", dict(attempt, task=ref), extra, 409)
                request("reservations", dict(attempt, task=dict(ref, ticket="0"*32)), client, 409)
                assert reserve("external")["state"] == "waiting"
                task_env = dict(env, OPENCTI_DTM_RUN_KEY="upgrade", DTM_GROUP_ID=str(running["group"]), DTM_TASK_ID=tid)
                promoted = json.loads(subprocess.check_output([*get[:-1], "promote", "-reserve"], env=task_env))
                assert promoted["task"] == ref and promoted["priority"] == 7 and promoted["state"] == "active", promoted
                request("reservations", dict(attempt, task=ref), client, 409)
                wait_for("reservations", lambda rows: rows[-1]["state"] == "released" and rows[-2]["state"] == "active")
                request("reservations/external/release", {}, client)
                wait_for("jobs/upgrade", lambda j: j.get("totals") is not None)
                print("PASS owned running task upgrade and automatic release before pending work", flush=True)
                # Keep an owned task reservation across FINISH and two different scheduler generations.
                request("jobs", {"plan": plan, "run_key": "retain", "resume_unstarted": True}, client)
                retained = wait_for("jobs/retain", lambda j: j["state"] == "running")
                tid, task = next((k, t) for k, t in retained["tasks"].items() if t["state"] == "running")
                keep_env = dict(env, OPENCTI_DTM_RUN_KEY="retain", DTM_GROUP_ID=str(retained["group"]), DTM_TASK_ID=tid)
                keep = [sys.executable, "-B", ROOT / "dtm/bin/getlock.py", "a", "-locktime", "4", "-waittime", "1", "-info", "Held benchmark",
                        "--operation", "restart", "--keep-after-return", "-reserve"]
                lease = json.loads(subprocess.check_output(keep, env=keep_env))
                assert lease["state"] == "active" and "inactive_since" not in lease
                inactive = wait_for("reservations", lambda rows: rows[-1].get("inactive_since"))[-1]
                assert inactive["expires"] == lease["expires"]
                assert request("machines/a")["active"] == 0 and request("machines/a")["inactive"] == 1
                assert request("machines/b")["available"] == 0
                assert request("jobs/retain")["tasks"][tid]["transfer_sha256"]
                assert subprocess.run(["docker", "inspect", task["endpoint"]["container"]], capture_output=True).returncode
                request("reservations/restart/release", {}, extra, 404)
                request("scheduler/handover", {"scheduler": request()["scheduler"], "reason": "inactive CPU"})
                assert request("machines/a")["inactive"] == 1
                print("PASS verified CPU return retained the benchmark without holding a worker", flush=True)
                retry_body = dict(plan=plan, run_key="restart-queue", resume_unstarted=True)
                request("jobs", dict(retry_body, resume_unstarted=1), client, 400)
                queued = request("jobs", retry_body, client)
                request("jobs", dict(plan=plan, run_key="manual-queue"), client)
                assert queued["state"] == "queued"
            finally:
                server.shutdown()
    print("PASS lease and completed jobs survived restart")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scheduler", help="full scheduler image ID")
    parser.add_argument("worker", help="full GCC/Make worker image ID")
    parser.add_argument("--platform", choices=("linux/arm64", "linux/amd64"), default="linux/arm64")
    parser.add_argument("--shared", action="store_true", help="Verify shared claims across controller restarts")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp).resolve(), args.scheduler, args.worker, args.platform, args.shared)
