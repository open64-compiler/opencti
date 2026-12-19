"""Disposable managed Linux Docker and Java managed-pool acceptance."""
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
from cti.dtm_hosts import ARCH, Engine
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store

UNITS = ["Regression/First", "Regression/Second"]


def packet(platform="linux/arm64", physical=False, units=UNITS):
    entries = {}
    manifest = {"schema": "opencti.regression-suite/v2",
                "worker": {"platform": platform, "compiler": "/usr/bin/gcc"},
                "cases": {unit + "/check.c": {"allow_overrides": False} for unit in units}}
    entries["regression-suite.json"] = Entry(0o644, json.dumps(manifest).encode())
    entries["run.opt"] = Entry(0o644, ('export SELECTIONS="' + " ".join(units) + '"\n').encode() +
                               b'export TESTS=check.c\nexport DATA_MODE=\nexport DATA_MODE_CHECK=false\n'
                               b'export MASTER_FILE_PATH="../Masters"\n')
    for i, unit in enumerate(units):
        base = "groups/" + unit
        entries[base + "/tmconfig"] = Entry(0o644, b"UNIT_DRIVER=regression.pl\n"
                                           b"RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n")
        delay = b"sleep(2);" if i else b"sleep(7);"
        if len(units) > 2:
            delay = b"sleep(8);"
        if physical:
            delay = b"sleep(10);" if i else b"sleep(18);"
        entries[base + "/Src/check.c"] = Entry(0o644, b"#include <stdio.h>\n#include <unistd.h>\n"
                                                 b"int main(void) {" + delay + b'puts("ok");return 0;}\n')
        entries[base + "/Masters/check.out"] = Entry(0o644, b"wrong\n" if i and len(units) == 2 else b"ok\n")
    return pack(entries)


def check(root, scheduler, worker, *, loopback=None, deployment=None):
    platform = (deployment or {}).get("platform", "linux/arm64")
    targets = deployment["ssh_hosts"] if deployment else ({"a": loopback} if loopback else {})
    engines = {host: Engine(worker, targets.get(host), platform=platform) for host in ("a", "b")}
    store = Store.create(root / "submitter")
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    extra = secrets.token_urlsafe(32)
    resumable = bool(os.getenv("DTM_TEST_RESUMABLE") or deployment or loopback)
    auto = not deployment and not loopback and bool(os.getenv("DTM_TEST_RETRY"))
    faults = not deployment and bool(os.getenv("DTM_TEST_FAULTS"))
    if faults:
        assert resumable
        from transport import interrupt_first_archive
        interrupt_first_archive(root)
    save(spool / "config.json", {"scheduler_image": scheduler, "worker_image": worker,
         "platform": platform, "ssh_hosts": targets, "local_hosts": sorted({"a", "b"} - targets.keys()),
         "clients": [{"actor": "second", "token": extra}], "resumable": resumable,
         "admin": {"actor": "operator", "token": admin}, "client": {"actor": "tester", "token": client}})
    scale = bool(os.getenv("DTM_TEST_SCALE")) and not deployment
    if scale:
        assert os.getenv("DTM_TEST_BROWSER")
    hosts = "".join(f"<machine><host>{host}</host><os>Linux</os><arch>{ARCH[platform]}</arch>"
                    "<cpus>1</cpus><service>native</service></machine>" for host in ("a", "b"))
    (spool / "site.xml").write_text(f"<dTM>{hosts}<pool><name>Default</name><host>a</host><host>b</host></pool></dTM>")
    archive = root / "input.tar"
    archive.write_bytes(packet(platform, bool(deployment)))
    config = root / "local.json"
    save(config, {})
    tm = [sys.executable, "-B", ROOT / "bin/TM.py", "--state-dir", store.root, "--config", config]
    plan = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--image", worker]))["plan_id"]

    def request(route="pools", body=None, token=admin, status=200):
        connection = HTTPConnection("127.0.0.1", port, timeout=90 if deployment else 30)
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
        deadline = time.monotonic() + (650 if route.startswith("jobs/reference-") else 180 if deployment else 60)
        while time.monotonic() < deadline:
            if route.startswith("jobs/") and not any(j["run_key"] == route[5:] for j in request()["jobs"]):
                time.sleep(.15)
                continue
            job = request(route)
            if route.startswith("jobs/") and route != "jobs/loss" and job["state"] in ("failed", "incomplete", "unknown"):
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
                    assert request("policies", token=extra)["second"]["slots"] == 1
                    if auto:
                        assert request("jobs/automatic/campaign", token=client) == combined
                        for key in ("limit", "withdraw"):
                            after = request("jobs/" + key + "/campaign")
                            expected = report["automatic_retry"][key]
                            assert after["state"] == expected["state"] and len(after["jobs"]) == expected["attempts"]
                    if faults:
                        assert request("jobs/retry")["totals"] == [1, 1, 0]
                        pending = request("jobs/unstarted")
                        assert pending["state"] == "incomplete" and all(t["retryable"] for t in pending["tasks"].values())
                        report["queue_restart"] = "reconciled without execution"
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
                change("policies/second", priority=5, max_priority=12, slots=1, pools=["Build"], default_pool="Build")
                assert set(request("policies", token=extra)) == {"second"}
                assert request("policies", token=extra)["second"]["priority"] == 5
                request("jobs", {"plan": plan, "run_key": "blocked", "pool": "Build/Default"}, extra, 403)
                request("jobs", {"plan": plan, "run_key": "blocked", "priority": 9000}, extra, 403)
                machines = request()["machines"]
                for machine, m in machines.items():
                    assert (m["os"], m["service"], m["device_type"]) == ("Linux", "native", "cpu")
                    assert m["load"]["transport"] == ("ssh" if machine in targets else "local")
                    assert m["load"]["memory_mib"] > 0
                    assert m["load"]["disk_mib"] > 0 and 0 <= m["load"]["idle"] <= 100
                ready = {host: machine["containers"][0] for host, machine in machines.items()}
                assert len(set(ready.values())) == 2
                load = machines["a"]["load"]
                budget = max(1, min(load["cores"], load.get("host_cores", load["cores"])) * 80 // 100)
                if scale:
                    assert budget >= 6, "Six-worker check requires at least eight visible cores"
                if os.getenv("DTM_TEST_BROWSER"):
                    subprocess.run(["node", Path(__file__).with_name("browser.mjs"), str(port), *ready.values()],
                                   input=admin, text=True, check=True, timeout=60,
                                   env={**os.environ, "DTM_TEST_BUDGET": str(budget)})
                report = {"scheduler": scheduler, "worker": worker, "machines": ready,
                          "runtime": "package" if os.getenv("DTM_TEST_RUNTIME") else "checkout",
                          "browser_checked": bool(os.getenv("DTM_TEST_BROWSER"))}
                if scale:
                    assert request()["capacity_percent"] == 80 and request()["worker_limits"] == {"a": budget-3, "b": budget-3}
                    request("capacity-grants/a/renew", {"revision": request()["revision"], "reason": "over cap",
                            "operation": "too-many", "slots": budget-1, "expires": 0}, status=400)
                    active_machines = request()["machines"]
                    expected = {c for m in active_machines.values() for c in m["containers"]}
                    assert len(expected) == 4
                    scale_input = root / "scale.tar"
                    scale_input.write_bytes(packet(platform, units=[*UNITS, "Regression/Third", "Regression/Fourth",
                                                                         "Regression/Fifth", "Regression/Sixth"]))
                    scaled = json.loads(subprocess.check_output([*tm, "plan", "--archive", scale_input,
                                                                "--image", worker]))["plan_id"]
                    request("jobs", {"run_key": "scale", "pool": "Build", "plan": scaled}, client)
                    busy = wait_for("jobs/scale", lambda j: all(t["state"] == "running" for t in j["tasks"].values()))
                    workers = {t["endpoint"]["container"] for t in busy["tasks"].values()}
                    assert expected < workers and len(workers) == 6
                    for host in ("a", "b"):
                        change("capacity-grants/" + host + "/renew", slots=1, expires=0)
                        assert request("machines/" + host)["available"] == 0
                    done = wait_for("jobs/scale", lambda j: j["state"] == "completed")
                    assert done["totals"] == [6, 6, 0]
                    transfers = [json.loads((spool / done["ticket"] / "units" / tid / "transfer.json").read_bytes())
                                 ["cases"][0] for tid in done["tasks"]]
                    common = min(t["ended_ns"] for t in transfers) - max(t["started_ns"] for t in transfers)
                    assert common > 0
                    ready = {h: m["containers"][0] for h, m in request()["machines"].items()}
                    report.update(machines=ready, scale={"engine_cores": load["cores"], "limit": budget, "browser_workers": 6, "overlap_ms": common//1000000,
                                  "reduced_while_busy": True, "cases_passed": 6})
                command = [*tm, "run", "--provider", "java-dtm", "--dtm-port", str(port),
                           "--plan", plan, "--pool", "Build", "--run-key", "test"]
                result = subprocess.Popen(command, stdout=subprocess.PIPE, env={**os.environ, "OPENCTI_DTM_TOKEN": client})
                both = wait_for("jobs/test", lambda j: all(t["state"] == "running" for t in j["tasks"].values()))
                assert {t["machine"] for t in both["tasks"].values()} == {"a", "b"}
                request("jobs/test", token=extra, status=404)
                request("jobs/test/cancel", {}, extra, 404)
                for task in both["tasks"].values():
                    assert task["endpoint"]["mailbox"] == resumable
                    assert task["endpoint"]["container"] == ready[task["machine"]]
                inspected = [json.loads(engines[h].cli("inspect", identifier).stdout)[0]
                             for h, identifier in ready.items()]
                for info in inspected:
                    assert info["State"]["Running"] and info["Image"] == engines[info["Config"]["Hostname"]].image
                    assert info["Id"] == ready[info["Config"]["Hostname"]]
                    assert info["HostConfig"]["NetworkMode"] == "none" and info["HostConfig"]["ReadonlyRootfs"]
                    assert not any(m["Type"] in {"bind", "volume"} for m in info["Mounts"])
                bound = {t["endpoint"]["engine"] for t in both["tasks"].values()}
                if deployment:
                    assert len(bound) == 2, "Use independent Docker engines"
                else:
                    assert len({i["State"]["Pid"] for i in inspected}) == 2
                report["distinct_engines"] = len(bound)
                report["worker_images"] = {host: engine.image for host, engine in engines.items()}
                report["resumable"] = resumable
                report["loopback_ssh"] = bool(loopback)
                report["load_counters"] = ["idle", "memory_mib", "disk_mib", "swap_used", "cpus", "cores"]
                report["policies"] = {"actor_isolation": True, "priority_ceiling": True, "fallback_restricted": True}
                report["isolation"] = {"pids": [i["State"]["Pid"] for i in inspected],
                                       "network": "none", "readonly_root": True, "host_mounts": 0}
                change("machines/a/drain")
                assert request("machines/a")["available"] == 0
                change("machines/b/drain")
                queued = {"plan": plan, "pool": "Build", "run_key": "next"}
                default = request("jobs", {"plan": plan, "run_key": "queued-cancel"}, extra)
                assert default["priority"] == 5 and default["pool"] == "Build"
                request("jobs/queued-cancel/cancel", {}, extra)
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
                output, _ = result.communicate(timeout=120 if deployment else 60)
                for host, identifier in [*ready.items(), ("a", cancelled_id)]:
                    assert engines[host].cli("container", "inspect", identifier, missing=True) is None
                final = json.loads(output)
                assert result.returncode == 1 and final["totals"] == [2, 1, 1], final
                first, second = final["tasks"].values()
                assert first["finished"] > second["started"] and second["finished"] > first["started"]
                assert second["attempts"][0]["tag"] == "DiffPgmOut"
                cases = []
                reconnects = 0
                for tid, task in final["tasks"].items():
                    directory = spool / final["ticket"] / "units" / tid
                    transfer = (directory / "transfer.json").read_bytes()
                    assert hashlib.sha256(transfer).hexdigest() == task["transfer_sha256"]
                    assert (directory / "ack.json").is_file()
                    reconnects += json.loads(transfer).get("reconnects", 0)
                    row, = json.loads(transfer)["cases"]
                    assert row["host"] == task["machine"] and row["attempt"] == task["attempts"][0]["id"]
                    assert row["files"]["evidence.tar"]["size"] > 0
                    cases.append({**{k: row[k] for k in ("host", "started_ns", "ended_ns", "attempt")},
                                  "evidence": row["files"]["evidence.tar"], "unit": task["unit"],
                                  "verdict": task["attempts"][0]["tag"]})
                overlap = min(row["ended_ns"] for row in cases) - max(row["started_ns"] for row in cases)
                assert overlap > 0, cases
                report.update(cases=cases, overlap_ms=overlap // 1000000)
                if faults:
                    assert (root / "interrupted").exists() and reconnects == 1, reconnects
                    report["interrupted_transfer_recovered"] = reconnects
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
                def kill_fixture(interrupted):
                    victim = interrupted["tasks"]["1"]["endpoint"]
                    info, = json.loads(subprocess.check_output(["docker", "inspect", victim["container"]]))
                    assert info["Name"] == "/opencti-dtm-unit-" + victim["owner"]
                    assert info["Config"]["Labels"]["org.opencti.local-store"] == interrupted["generation"]
                    subprocess.run(["docker", "kill", victim["container"]], check=True, capture_output=True)

                if faults:
                    change("machines/b/enable")
                    request("jobs", dict(queued, run_key="loss"), client)
                    interrupted = wait_for("jobs/loss", running_executable)
                    kill_fixture(interrupted)
                    lost = wait_for("jobs/loss", lambda j: j["state"] == "incomplete")
                    assert lost["tasks"]["1"]["retryable"] and lost["tasks"]["2"]["state"] == "completed"
                    request("jobs/test/retry", {"run_key": "unneeded"}, client, 409)
                    request("jobs/loss/retry", {"run_key": "foreign"}, extra, 404)
                    retry = request("jobs/loss/retry", {"run_key": "retry"}, client)
                    assert retry["attempt"] == 2 and retry["retry_of"] == "loss"
                    assert list(retry["tasks"]) == ["1"] and retry["tasks"]["1"]["unit"] == UNITS[0]
                    assert retry["tasks"]["1"]["run_key"] != lost["tasks"]["1"]["run_key"]
                    assert request("jobs/loss/retry", {"run_key": "retry"}, client)["ticket"] == retry["ticket"]
                    request("jobs/loss/retry", {"run_key": "another"}, client, 409)
                    recovered = wait_for("jobs/retry", lambda j: j["state"] == "completed")
                    assert recovered["totals"] == [1, 1, 0]
                    assert request("jobs/loss")["tasks"]["2"] == lost["tasks"]["2"]
                    report["lost_worker"] = {"unit": UNITS[0], "attempt": 2, "retried_cases": 1,
                                             "sibling_preserved": True, "duplicate_retry_rejected": True}
                    change("machines/b/drain")
                if auto:
                    change("machines/b/enable")
                    request("jobs", dict(queued, run_key="automatic", retry_lost=True), client)
                    interrupted = wait_for("jobs/automatic", running_executable)
                    kill_fixture(interrupted)

                    def recovered_campaign(snapshot):
                        state = snapshot["campaigns"]["automatic"]["state"]
                        if state in ("incomplete", "unknown"):
                            raise AssertionError(request("jobs/automatic/campaign"))
                        return state == "completed"

                    wait_for("pools", recovered_campaign)
                    original = request("jobs/automatic")
                    combined = request("jobs/automatic/campaign", token=client)
                    request("jobs/automatic/campaign", token=extra, status=404)
                    request("jobs/automatic/retry", {"run_key": "duplicate"}, client, 409)
                    assert original["tasks"]["1"]["worker_lost"] and original["tasks"]["2"]["state"] == "completed"
                    assert combined["totals"] == [2, 1, 1] and len(combined["jobs"]) == 2
                    retry = request("jobs/" + original["retry_key"])
                    assert list(retry["tasks"]) == ["1"] and retry["totals"] == [1, 1, 0]
                    for key in ("run_key", "endpoint"):
                        assert retry["tasks"]["1"][key] != original["tasks"]["1"][key]
                    assert combined["units"][UNITS[1]] == dict(original["tasks"]["2"], job="automatic")
                    repeated = subprocess.run([*command[:-1], "automatic", "--retry-lost"], capture_output=True,
                                              timeout=15, env={**os.environ, "OPENCTI_DTM_TOKEN": client})
                    assert repeated.returncode == 1 and json.loads(repeated.stdout) == combined, repeated
                    report["automatic_retry"] = {"attempts": len(combined["jobs"]), "retried_cases": 1,
                                                 "sibling_preserved": True, "totals": combined["totals"],
                                                 "owner_checked": True, "duplicate_retry_rejected": True}

                    for root_key, count, expected in (("limit", 3, "incomplete"), ("withdraw", 2, "cancelled")):
                        request("jobs", dict(queued, run_key=root_key, retry_lost=True), client)
                        for attempt in range(1, count + 1):
                            summary = wait_for("pools", lambda p: len(p["campaigns"][root_key]["jobs"]) == attempt)
                            last = summary["campaigns"][root_key]["jobs"][-1]
                            running = wait_for("jobs/" + last, running_executable)
                            assert running.get("attempt", 1) == attempt
                            if expected == "cancelled" and attempt == count:
                                request("jobs/" + root_key + "/cancel", {}, client)
                            else:
                                kill_fixture(running)
                        wait_for("pools", lambda p: p["campaigns"][root_key]["state"] == expected)
                        stopped = request("jobs/" + root_key + "/campaign")
                        assert len(stopped["jobs"]) == count and stopped["totals"] is None
                        assert stopped["completed_units"] == 1
                        request("jobs/" + last + "/retry", {"run_key": "excess"}, client, 409)
                        report["automatic_retry"][root_key] = {"state": stopped["state"], "attempts": count}
                    change("machines/b/drain")
                # The physical fixture refreshes both engines over SSH before
                # the renewal. Allow time for those remote probes.
                change("capacity-grants/a/renew", slots=1, expires=int(time.time()) + (15 if deployment else 2))
                wait_for("machines/a", lambda m: m["status"] == "expired" and not m["containers"])
                change("capacity-grants/a/revoke")
                if not deployment and os.getenv("DTM_TEST_PACKAGE"):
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
                if faults:
                    request("jobs", dict(queued, run_key="unstarted"), client)
                    assert request("jobs/unstarted")["state"] == "queued"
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
