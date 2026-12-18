"""Disposable two-unit Linux ARM64 Docker and Java managed-pool acceptance."""
from http.client import HTTPConnection
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

ROOT = Path(os.getenv("DTM_TEST_RUNTIME", Path(__file__).resolve().parents[2])).resolve()
sys.path.insert(0, str(ROOT))
from cti.catalog import Catalog
from cti.dtm_pools import save
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store

UNITS = ["Regression/First", "Regression/Second"]


def packet():
    entries = {}
    manifest = {"schema": "opencti.regression-suite/v2",
                "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
                "cases": {unit + "/check.c": {"allow_overrides": False} for unit in UNITS}}
    entries["regression-suite.json"] = Entry(0o644, json.dumps(manifest).encode())
    entries["run.opt"] = Entry(0o644, b'export SELECTIONS="Regression/First Regression/Second"\n'
                               b'export TESTS=check.c\nexport DATA_MODE=\nexport DATA_MODE_CHECK=false\n'
                               b'export MASTER_FILE_PATH="../Masters"\n')
    for i, unit in enumerate(UNITS):
        base = "groups/" + unit
        entries[base + "/tmconfig"] = Entry(0o644, b"UNIT_DRIVER=regression.pl\n"
                                           b"RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n")
        delay = b"sleep(2);" if i else b"sleep(7);"
        entries[base + "/Src/check.c"] = Entry(0o644, b"#include <stdio.h>\n#include <unistd.h>\n"
                                                 b"int main(void) {" + delay + b'puts("ok");return 0;}\n')
        entries[base + "/Masters/check.out"] = Entry(0o644, b"wrong\n" if i else b"ok\n")
    return pack(entries)


def check(root, scheduler, worker):
    store = Store.create(root / "submitter")
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    save(spool / "config.json", {"scheduler_image": scheduler, "worker_image": worker,
         "admin": {"actor": "operator", "token": admin}, "client": {"actor": "tester", "token": client}})
    hosts = "".join(f"<machine><host>{host}</host><os>Linux</os><arch>aarch64</arch>"
                    "<cpus>1</cpus><service>native</service></machine>" for host in ("a", "b"))
    (spool / "site.xml").write_text(f"<dTM>{hosts}<pool><name>Default</name><host>a</host><host>b</host></pool></dTM>")
    archive = root / "input.tar"
    archive.write_bytes(packet())
    config = root / "local.json"
    save(config, {})
    tm = [sys.executable, "-B", ROOT / "bin/TM.py", "--state-dir", store.root, "--config", config]
    plan = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--image", worker]))["plan_id"]

    def request(route="pools", body=None, token=admin, status=200):
        connection = HTTPConnection("127.0.0.1", port, timeout=20)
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
        deadline = time.monotonic() + (650 if route.startswith("jobs/reference-") else 60)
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

    for iteration in range(2):
        with make_server(0, store.root, dtm_pool_root=spool) as server:
            port = server.server_address[1]
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                if iteration:
                    assert request()["revision"] == revision and request()["scheduler"] != generation
                    assert request("jobs/test") == final
                    break
                request(token="wrong", status=401)
                request("pools", {}, client, 403)
                generation = request()["scheduler"]
                body = change("pools", pool="Build")
                request("pools", dict(body, pool="Other"), status=409)
                request("pools", dict(body, operation="stale"), status=409)
                for host in ("a", "b"):
                    change("pools/Build/members", machine=host)
                    change("machines/" + host + "/enable")
                    grant = change("capacity-grants", machine=host, slots=1, expires=0)
                    request("capacity-grants", dict(grant, operation="duplicate", revision=request()["revision"]), status=409)
                machines = request()["machines"]
                ready = {host: machine["containers"][0] for host, machine in machines.items()}
                assert len(set(ready.values())) == 2
                if os.getenv("DTM_TEST_BROWSER"):
                    subprocess.run(["node", Path(__file__).with_name("browser.mjs"), str(port), *ready.values()],
                                   input=admin, text=True, check=True, timeout=60)
                report = {"scheduler": scheduler, "worker": worker, "machines": ready,
                          "runtime": "package" if os.getenv("DTM_TEST_RUNTIME") else "checkout",
                          "browser_checked": bool(os.getenv("DTM_TEST_BROWSER"))}
                command = [*tm, "run", "--provider", "java-dtm", "--dtm-port", str(port),
                           "--plan", plan, "--pool", "Build", "--run-key", "test"]
                result = subprocess.Popen(command, stdout=subprocess.PIPE, env={**os.environ, "OPENCTI_DTM_TOKEN": client})
                both = wait_for("jobs/test", lambda j: all(t["state"] == "running" for t in j["tasks"].values()))
                assert {t["machine"] for t in both["tasks"].values()} == {"a", "b"}
                for task in both["tasks"].values():
                    assert task["endpoint"]["container"] == ready[task["machine"]]
                inspected = json.loads(subprocess.check_output(["docker", "inspect", *ready.values()]))
                for info in inspected:
                    assert info["State"]["Running"] and info["Image"] == worker
                    assert info["Id"] == ready[info["Config"]["Hostname"]]
                    assert info["HostConfig"]["NetworkMode"] == "none" and info["HostConfig"]["ReadonlyRootfs"]
                    assert not any(m["Type"] in {"bind", "volume"} for m in info["Mounts"])
                assert len({i["State"]["Pid"] for i in inspected}) == 2
                report["isolation"] = {"pids": [i["State"]["Pid"] for i in inspected],
                                       "network": "none", "readonly_root": True, "host_mounts": 0}
                change("machines/a/drain")
                assert request("machines/a")["available"] == 0
                change("machines/b/drain")
                queued = {"plan": plan, "pool": "Build", "run_key": "next"}
                request("jobs", {**queued, "run_key": "queued-cancel"}, client)
                request("jobs/queued-cancel/cancel", {}, client)
                no_start = wait_for("jobs/queued-cancel", lambda j: j["state"] == "cancelled")
                assert all("endpoint" not in task for task in no_start["tasks"].values())
                request("jobs", queued, client)
                change("pools/Build/members/remove", machine="a")
                change("machines/a/enable")
                time.sleep(.3)
                assert request("jobs/next")["state"] == "queued"
                change("pools/Build/members", machine="a")
                next_job = wait_for("jobs/next", lambda j: j["state"] == "running")
                assert next_job["tasks"]["1"]["machine"] == "a"
                def running_executable(job):
                    marker = spool / job["ticket"] / "units/1/phase.json"
                    return marker.is_file() and json.loads(marker.read_bytes())["phase"] == "run" and (
                        json.loads(marker.read_bytes())["state"] == "running")
                wait_for("jobs/next", running_executable)
                cancelled_id = next_job["tasks"]["1"]["endpoint"]["container"]
                request("jobs/next/cancel", {}, client)
                cancelled = wait_for("jobs/next", lambda j: j["state"] == "cancelled")
                stopped, pending = cancelled["tasks"].values()
                assert stopped["dispatch"] == 5 and stopped["attempts"][0]["status"] == "cancelled", stopped
                assert pending["state"] == "cancelled" and "endpoint" not in pending
                assert request("machines/a")["active"] == 0
                report["cancellation"] = {"running": cancelled_id, "phase": "run", "dispatch": stopped["dispatch"],
                                          "retained": stopped["attempts"][0]["tag"], "queued_never_started": True}
                for identifier in [*ready.values(), cancelled_id]:
                    gone = subprocess.run(["docker", "container", "inspect", identifier], capture_output=True)
                    assert gone.returncode and b"No such" in gone.stderr, gone
                output, _ = result.communicate(timeout=60)
                final = json.loads(output)
                assert result.returncode == 1 and final["totals"] == [2, 1, 1], final
                first, second = final["tasks"].values()
                assert first["finished"] > second["started"] and second["finished"] > first["started"]
                assert second["attempts"][0]["tag"] == "DiffPgmOut"
                cases = []
                for tid, task in final["tasks"].items():
                    directory = spool / final["ticket"] / "units" / tid
                    transfer = (directory / "transfer.json").read_bytes()
                    assert hashlib.sha256(transfer).hexdigest() == task["transfer_sha256"]
                    assert (directory / "ack.json").is_file()
                    row, = json.loads(transfer)["cases"]
                    assert row["host"] == task["machine"] and row["attempt"] == task["attempts"][0]["id"]
                    assert row["files"]["evidence.tar"]["size"] > 0
                    cases.append({**{k: row[k] for k in ("host", "started_ns", "ended_ns", "attempt")},
                                  "evidence": row["files"]["evidence.tar"], "unit": task["unit"],
                                  "verdict": task["attempts"][0]["tag"]})
                overlap = min(row["ended_ns"] for row in cases) - max(row["started_ns"] for row in cases)
                assert overlap > 0, cases
                report.update(cases=cases, overlap_ms=overlap // 1000000)
                # Neither original container nor its controller-side workspace is available to replay.
                parked = (spool / final["ticket"]).rename(root / "offline")
                catalog = Catalog(store)
                attempt = second["attempts"][0]["id"]
                _, data = catalog.replay.bundle(attempt, catalog.portable[attempt])
                bundle = root / "failure.zip"
                bundle.write_bytes(data)
                cli = [sys.executable, "-B", ROOT / "tools/cti-session", "--state-dir", root / "sessions"]
                opened = json.loads(subprocess.check_output([*cli, "open", "--bundle", bundle, "--json", "--no-attach"]))
                try:
                    assert opened["readiness"]["replay_ready"]
                    for phase, code in [("compile", 0), ("run", 0), ("compare", 1)]:
                        replay = subprocess.run([*cli, "phase", opened["session_id"], phase], capture_output=True)
                        assert replay.returncode == code, replay
                finally:
                    subprocess.run([*cli, "remove", opened["session_id"]], check=True)
                parked.rename(spool / final["ticket"])
                report["replay"] = {"compile": 0, "run": 0, "compare": 1, "original_workers_removed": True}
                assert request("jobs", dict(queued, run_key="test"), client) == final
                assert request("allocations/" + final["ticket"], token=client) == final
                from copy import deepcopy
                from cti.dtm_managed import restore
                copy = deepcopy(final)
                copy["state"] = copy["tasks"]["2"]["state"] = "running"
                del copy["tasks"]["2"]["transfer_sha256"]
                before = store.records()
                restore(store, spool, copy)
                assert copy == final and store.records() == before
                task_dir = spool / final["ticket"] / "units/2"
                raw = (task_dir / "receipt.json").read_bytes()
                (task_dir / "receipt.json").write_bytes(raw + b" ")
                copy["state"] = copy["tasks"]["2"]["state"] = "running"
                restore(store, spool, copy)
                assert copy["state"] == "unknown" and store.records() == before
                (task_dir / "receipt.json").write_bytes(raw)
                evidence = task_dir / "state/native-work" / attempt / "output/evidence.tar"
                source = evidence.read_bytes()
                evidence.write_bytes(source[:-1] + b"x")
                restore(store, spool, copy)
                assert copy["state"] == "unknown" and store.records() == before
                evidence.write_bytes(source)
                report["integrity"] = {"corrupt_receipt_rejected": True, "corrupt_archive_rejected": True,
                                       "duplicate_import_unchanged": True}
                change("capacity-grants/a/renew", slots=1, expires=int(time.time()) + 2)
                wait_for("machines/a", lambda m: m["status"] == "expired" and not m["containers"])
                change("capacity-grants/a/revoke")
                if os.getenv("DTM_TEST_PACKAGE"):
                    from cti.native_catalog import resolve_plan
                    from cti.config import ResourcePolicy
                    change("capacity-grants", machine="a", slots=1, expires=0)
                    change("machines/b/enable")
                    package = Path(os.environ["DTM_TEST_PACKAGE"])
                    packets = sorted((package / "cti_regression").glob("*-inputs.tar"))
                    assert len(packets) == 7
                    keys = []
                    for i, source in enumerate(packets):
                        pinned = resolve_plan(store, source.read_bytes(), worker, native_only=True,
                                              resource_policy=ResourcePolicy({}))
                        key = f"reference-{i}"
                        keys.append(key)
                        request("jobs", {"pool": "Default", "plan": pinned["id"], "run_key": key}, client)
                    results, campaigns = {}, []
                    hosts_used = set()
                    for key in keys:
                        job = wait_for("jobs/" + key, lambda j: j["state"] not in ("running", "queued"))
                        assert job["state"] == "completed", job
                        for task in job["tasks"].values():
                            hosts_used.add(task["machine"])
                            for item in task["attempts"]:
                                assert item["test"] not in results
                                results[item["test"]] = item["tag"]
                        campaigns.append({"packet": packets[len(campaigns)].name, "plan": job["plan"],
                                          "assignments": [{"machine": t["machine"], "container": t["endpoint"]["container"],
                                                           "cases": len(t["attempts"]), "transfer": t["transfer_sha256"]}
                                                          for t in job["tasks"].values()]})
                        print(key, job["totals"], flush=True)
                    assert hosts_used == {"a", "b"} and len(results) == 87 and set(results.values()) == {"SuccessExec"}
                    report["campaigns"] = {"plans": len(keys), "SuccessExec": len(results), "details": campaigns}
                    print("Seven managed plans passed all 87 cases across both machines", flush=True)
                revision = request()["revision"]
            finally:
                server.shutdown()
    print(json.dumps(report, indent=2), flush=True)
    if target := os.getenv("DTM_TEST_REPORT"):
        with open(target, "x") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="managed-dtm-") as directory:
        check(Path(directory).resolve(), *sys.argv[1:])
