"""Verify the packaged Java dTM target using an isolated result store and real ARM64 Docker."""

import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from cti.config import ResourcePolicy
from cti.native_catalog import resolve_plan
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store

TARGET = "java-dtm"
RUNS = "/v1/execution-providers/java-dtm/jobs"
SUBMIT = "/v1/test-launch/submissions"
CASE = "Regression/lno/bug15841.c"
MASTER = "groups/Regression/lno/Masters/bug15841.out"
SOURCE = "groups/Regression/lno/Src/bug15841.c"
TERMINAL = {"completed", "cancelled", "incomplete", "error"}


def command(argv, *, cwd=None, status=0):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=180)
    if result.returncode != status:
        raise AssertionError((argv, result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def wait(probe, description, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(.25)
    raise AssertionError("Timed out waiting for " + description)


@contextmanager
def scheduler(args, root, spool, slots):
    name = "opencti-dtm-check-" + uuid4().hex[:12]
    with (root / f"{slots}-slot-scheduler.log").open("wb") as log:
        process = subprocess.Popen(["docker", "run", "--rm", "--name", name, "--pull=never",
            "--platform", "linux/arm64", "--read-only", "--network", "none",
            "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--tmpfs", "/tmp:rw,nosuid,nodev", "--mount", f"type=bind,source={spool},target=/bridge",
            args.scheduler, "--slots", str(slots)], stdout=log, stderr=log)
    try:
        def ready():
            if process.poll() is not None:
                raise AssertionError((root / f"{slots}-slot-scheduler.log").read_text())
            path = spool / "scheduler.json"
            return path.exists() and json.loads(path.read_bytes())["slots"] == slots
        wait(ready, "Java dTM scheduler", 20)
        yield
    finally:
        if process.poll() is None:
            command(["docker", "stop", "-t", "5", name])
        process.wait(timeout=15)


@contextmanager
def dashboard(package, root, spool, state, fixtures, failure_id, slow_id):
    path = root / "dashboard.log"
    with path.open("wb") as log:
        process = subprocess.Popen([sys.executable, "-B", "-m", "cti.serve",
            "--state-dir", str(state), "--port", "0", "--enable-launcher", "--enable-replay",
            "--dtm-provider-root", str(spool), "--config", str(root / "config.json"), "--overview-source", f"Fixtures={fixtures}",
            "--launch-preset", f"Intentional failure={failure_id}", "--launch-preset", f"Slow fixture={slow_id}"],
            cwd=package, stdout=log, stderr=log)
    try:
        def listening():
            output = path.read_text()
            if process.poll() is not None:
                raise AssertionError(output)
            return re.search(r"OpenCTI listening on (http://127\.0\.0\.1:\d+)", output)
        base = wait(listening, "dashboard", 15)[1]
        with urlopen(base + "/launch", timeout=20) as response:
            html = response.read()
        tokens = dict(re.findall(rb'<meta name="cti-browser-(token|intent)" content="([^"]+)">', html))
        headers = {"Authorization": "Bearer " + tokens[b"token"].decode(),
                   "X-CTI-Intent": tokens[b"intent"].decode(), "Origin": base}

        def request(path, body=None, status=200, as_json=True):
            data = None if body is None else json.dumps(body).encode()
            query = Request(base + path, data=data, headers={**headers, "Content-Type": "application/json"})
            try:
                response = urlopen(query, timeout=45)
            except HTTPError as exc:
                response = exc
            with response:
                result = response.read()
                assert response.status == status, (path, response.status, result[:1500])
            return json.loads(result)["data"] if as_json else result

        yield request
    finally:
        process.terminate()
        process.wait(timeout=20)


def fixture(store, raw, image, *, slow):
    entries = archive_entries(raw)
    if slow:
        entries[SOURCE] = Entry(0o644, b"#include <unistd.h>\nint main(void) { sleep(20); return 0; }\n")
    else:
        entries[MASTER] = Entry(0o644, b"Intentional dTM validation mismatch.\n")
    plan = resolve_plan(store, pack(entries), image, native_only=True, resource_policy=ResourcePolicy({}))
    return plan["id"]


def submit(request, image, tests, preset="Suite defaults"):
    ticket = uuid4().hex
    body = {"request_id": ticket, "compiler": image, "machine": TARGET, "preset": preset, "tests": tests}
    first = request(SUBMIT, body)
    second = request(SUBMIT, body)
    assert [job["run_id"] for job in first["jobs"]] == [job["run_id"] for job in second["jobs"]]
    assert all(job["target"] == TARGET for job in first["jobs"])
    return ticket, first["jobs"][0]["run_id"]


def complete(request, tickets):
    def check():
        jobs = [request(f"{RUNS}/{ticket}") for ticket in tickets]
        return jobs if all(job["state"] in TERMINAL for job in jobs) else None
    return wait(check, "terminal dTM submissions", 650)


def cancellation(request, image):
    active, run = submit(request, image, [CASE], "Slow fixture")

    def running():
        job = request(f"{RUNS}/{active}")["children"][0]
        if job["state"] != "running":
            return False
        progress = request(f"/v1/runs/{run}/progress")
        return any(phase["phase"] == "run" and phase["state"] == "running"
                   for attempt in progress["attempts"]["items"] for phase in attempt["phase_progress"])

    wait(running, "active native executable", 20)
    queued, _ = submit(request, image, [CASE], "Slow fixture")
    wait(lambda: request(f"{RUNS}/{queued}")["children"][0]["scheduler_job"], "queued Java task", 10)
    assert request(f"{RUNS}/{queued}")["state"] == "queued"
    matrix = request(f"/run-matrix?submission={queued}", as_json=False)
    assert b"Cancel submission" in matrix
    request(f"{RUNS}/{queued}/cancel", {})
    pending, = complete(request, [queued])
    assert pending["state"] == "cancelled"
    assert not request(f"{RUNS}/{queued}/results")["children"][0]["attempts"]
    request(f"{RUNS}/{active}/cancel", {})
    running_job, = complete(request, [active])
    assert running_job["state"] == "cancelled"
    partial = request(f"{RUNS}/{active}/results")["children"][0]
    assert partial["attempts"][0]["verdict"] == "cancelled"
    observed = request(f"/v1/runs/{run}/progress")
    assert observed["counts"]["cancelled"] == 1
    return {"queued": pending["state"], "running": running_job["state"], "running_evidence": partial["state"]}


def failure(request, package, state, image):
    ticket, run = submit(request, image, [CASE], "Intentional failure")
    completed, = complete(request, [ticket])
    assert completed["state"] == "completed"
    results = request(f"{RUNS}/{ticket}/results")["children"][0]
    assert results["state"] == "verified"
    attempt = results["attempts"][0]["attempt_id"]
    endpoint = "/v1/attempts/" + attempt
    assert request(endpoint)["raw_tag"] == "DiffPgmOut"
    saved = {suffix: request(endpoint + suffix, as_json=False)
             for suffix in ("/artifacts", "/baseline", "/session-bundle")}
    session = request(endpoint + "/session", {})
    assert session["readiness"]["replay_ready"] and session["cwd"].endswith("/Regression/lno")
    session_id = session["session_id"]
    cli = [str(package / "tools/cti-session"), "--state-dir", str(state / "debug-sessions")]
    try:
        phases = {"compile": 0, "run": 0, "compare": 1}
        for phase, code in phases.items():
            command([*cli, "phase", session_id, phase], cwd=package, status=code)
        assert saved == {suffix: request(endpoint + suffix, as_json=False) for suffix in saved}
    finally:
        command([*cli, "remove", session_id], cwd=package)
    assert run == results["run_id"]
    return {"tag": "DiffPgmOut", "phases": phases, "original_evidence_unchanged": True}


def campaigns(request, image, definitions):
    tickets = []
    for cases in sorted(definitions, key=len, reverse=True):
        for start in range(0, len(cases), 40):
            tickets.append(submit(request, image, cases[start:start + 40])[0])
    completed = complete(request, tickets)
    assert all(child["scheduler_job"] for job in completed for child in job["children"])
    assert all(job["state"] == "completed" for job in completed)
    tags = Counter()
    tests = set()
    for ticket in tickets:
        fetched = request(f"{RUNS}/{ticket}/results")
        assert fetched["state"] == "verified"
        matrix = request(f"/run-matrix?submission={ticket}", as_json=False)
        for child in fetched["children"]:
            assert child["results"].encode() in matrix
            for attempt in child["attempts"]:
                assert attempt["test"] not in tests
                tests.add(attempt["test"])
                raw = request("/v1/attempts/" + attempt["attempt_id"])
                tags[raw["raw_tag"]] += 1
    assert tests == {test for cases in definitions for test in cases}
    assert tags == {"SuccessExec": 87}, tags
    return {"cases": len(tests), "successful": tags["SuccessExec"], "submissions": len(tickets)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--scheduler", required=True)
    parser.add_argument("--output", type=Path, required=True, help="a fresh private working directory")
    args = parser.parse_args()
    package = args.package.resolve()
    root = args.output.resolve()
    root.mkdir(mode=0o700)
    (root / "config.json").write_text("{}\n")
    spool = root / "bridge"
    spool.mkdir(mode=0o700)
    state = Store.create(root / "results")
    fixtures = Store.create(root / "fixtures")
    definitions = []
    packets = sorted((package / "cti_regression").glob("*-inputs.tar"))
    assert len(packets) == 7
    original = {packet: hashlib.sha256(packet.read_bytes()).hexdigest() for packet in packets}
    for packet in packets:
        plan = resolve_plan(state, packet.read_bytes(), args.worker, native_only=True, resource_policy=ResourcePolicy({}))
        definitions.append(sorted(test["id"] for test in plan["tests"]))
    lno = (package / "cti_regression/lno-inputs.tar").read_bytes()
    failure_id = fixture(fixtures, lno, args.worker, slow=False)
    slow_id = fixture(fixtures, lno, args.worker, slow=True)
    with dashboard(package, root, spool, state.root, fixtures.root, failure_id, slow_id) as request:
        providers = request("/v1/execution-providers")
        assert TARGET in providers["providers"]
        assert sum(any(choice["machine"] == TARGET for choice in item["choices"])
                   for item in request("/v1/test-launch/catalog")["tests"]) == 0
        with scheduler(args, root, spool, 1):
            priority = request("/v1/execution-providers/java-dtm/check", {"machine": TARGET, "compiler": args.worker})
            assert priority["status"]["state"] == "checked", priority
            cancelled = cancellation(request, args.worker)
            print("Verified queued and active dTM cancellation", flush=True)
            replayed = failure(request, package, state.root, args.worker)
            print("Verified dTM comparison failure and independent Docker replay", flush=True)
        with scheduler(args, root, spool, 4):
            totals = campaigns(request, args.worker, definitions)
    assert original == {packet: hashlib.sha256(packet.read_bytes()).hexdigest() for packet in packets}
    report = {"architecture": "linux/arm64", "scheduler": "Java dTM", "slots": 4,
              "campaigns": 7, **totals, "cancellation": cancelled, "failure": replayed,
              "approved_packets_unchanged": True}
    (root / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
