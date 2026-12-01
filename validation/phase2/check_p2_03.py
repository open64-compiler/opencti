"""Kill and restart the controller around durable local Docker dispatch boundaries."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker, OWNER_LABEL, STORE_LABEL
from cti.docker_jobs import ACTIVE
from cti.snapshots import Entry, pack
from cti.store import Store, canonical, sha256
from cti.test_manager import DEFAULT_OPTIONS
from validation.phase1.acceptance import read_json
from validation.phase2.check_p2_01 import inventory, request

TEST = "Regression/Dispatch/slow.c"
CHILD = b"OpenCTI child started"
STDERR = b"OpenCTI child stderr"

HOLD = """
from pathlib import Path
import sys
import time
import cti.docker_jobs as jobs
from cti.serve import main
name, marker, release = sys.argv[1:4]
sys.argv = [sys.argv[0], *sys.argv[4:]]
marker, release = Path(marker), Path(release)


def boundary(event):
    if event == name and not marker.exists():
        marker.touch()
        while not release.exists():
            time.sleep(0.025)


jobs.dispatch_boundary = boundary
{setup_code}
raise SystemExit(main())
"""


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def wait_for(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.08)
    raise RuntimeError("Condition did not settle before the validation deadline")


def setup(root, image, slow=False, phase_timeout=False):
    root.mkdir(mode=0o700)
    store = Store.create(root / "state")
    token = secrets.token_urlsafe(32)
    config = {"image_id": image, "client_token": token}
    if slow:
        archive = root / "inputs.tar"
        master = b"expected\n"
        entries = {
            "run.opt": Entry(0o644, DEFAULT_OPTIONS.encode()),
            "groups/Regression/tmconfig": Entry(
                0o644, b"CHILDREN=Dispatch\nUNIT_DRIVER=regression.pl\nTIME_LIMIT=1\n"
                b"MASTER_FILE_PATH=../Masters\nRUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n"
                b"RUN_TESTS_CHECK_CORE=false\nOUTPUT_COMPARE=true\n" + (b"LIMIT_OPTIONS=-s2\n" if phase_timeout else b""),
            ),
            "groups/Regression/Dispatch/Masters/slow.out": Entry(0o644, master),
            "groups/Regression/Dispatch/Src/slow.c": Entry(0o644, b"""\
#include <stdio.h>
#include <unistd.h>
#include <sys/wait.h>
int main(void) {
    pid_t child = fork();
    if (child < 0) return 1;
    if (!child) {
        puts("OpenCTI child started");
        fflush(stdout);
        fputs("OpenCTI child stderr\\n", stderr);
        fflush(stderr);
        sleep(60);
        return 0;
    }
    return waitpid(child, 0, 0) < 0;
}
"""),
        }
        archive.write_bytes(pack(entries))
        config.update(inputs_archive=str(archive), approved_masters={TEST: sha256(master)})
    path = root / "docker.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(config))
    return store, path, {"Authorization": "Bearer " + token}


@contextmanager
def controller(store, config, hold="", env=None, setup_code=""):
    root = store.root.parent
    marker = root / ("hold-" + uuid.uuid4().hex)
    release = marker.with_suffix(".release")
    log = marker.with_suffix(".log")
    command = [sys.executable, "-B", "-c", HOLD.format(setup_code=setup_code), hold, str(marker), str(release),
               "--state-dir", str(store.root), "--docker-config", str(config), "--port", "0"]
    with log.open("wb") as stream:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        def address():
            require(process.poll() is None, log.read_text())
            ready = re.search(r"http://127\.0\.0\.1:[0-9]+", log.read_text())
            return ready[0] if ready else None

        yield process, wait_for(address), marker, release
    finally:
        release.touch()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def post(url, path, headers, body=None):
    status, response = request(url, "POST", path, body, headers)
    require(status == 200, str(response))
    return response["data"]


def submit(url, headers, key, slow=False):
    plan = post(url, "/v1/run-plans", headers, {"test": TEST} if slow else {"case": "FT03"})
    route = f"/v1/run-plans/{plan['id']}/submissions"
    before = time.time()
    return post(url, route, headers, {"submission_key": key}), route, before


def row_for(store, job):
    return next(row["data"] for row in reversed(store.records())
                if row["kind"] == "run" and row["key"][1] == job["id"])


def named_worker(worker, store, job):
    dispatch = row_for(store, job)["docker_dispatch"]
    scope = dispatch["scope"]
    return worker.inspect(f"opencti-run-{scope[:16]}-{job['id']}", job["id"], scope, dispatch["container_id"])


def terminal(url, job, expected, code=None):
    def finished():
        result = read_json(url, f"/v1/jobs/{job['id']}")
        return result if result["state"] not in ACTIVE else None

    result = wait_for(finished, 50)
    require(result["state"] == expected, str(result))
    require(code is None or result["error"]["code"] == code, str(result))
    return result


def events(store, job, since):
    scope = row_for(store, job)["docker_dispatch"]["scope"]
    raw = subprocess.check_output(
        ["docker", "events", "--since", str(int(since) - 2), "--until", str(int(time.time()) + 1),
         "--filter", "type=container", "--filter", f"label={OWNER_LABEL}={job['id']}",
         "--filter", f"label={STORE_LABEL}={scope}", "--format", "{{json .}}"],
        timeout=8, text=True,
    )
    return [json.loads(line) for line in raw.splitlines()]


def verify_starts(store, job, since, expected, worker_id=None):
    started = [item["Actor"]["ID"] for item in events(store, job, since) if item["Action"] == "start"]
    require(len(started) == expected, f"Expected {expected} launches, saw {started}")
    if worker_id:
        require(started == [worker_id], f"Ownership changed across restart: {started}")
    return started


def check_restart(output, worker, boundary):
    store, config, headers = setup(output, worker.image)
    with controller(store, config, hold=boundary) as (process, url, marker, _):
        job, route, started = submit(url, headers, "restart")
        wait_for(marker.exists)
        before = named_worker(worker, store, job)
        require((before is None) == (boundary == "before_create"), "Unexpected worker identity at the crash")
        process.kill()
        process.wait()
    if boundary == "after_start":
        offline = {**os.environ, "DOCKER_CONTEXT": "", "DOCKER_HOST": f"unix://{output}/missing.sock"}
        with controller(store, config, env=offline) as (_, url, _, _):
            def disconnected():
                return read_json(url, f"/v1/jobs/{job['id']}")["state"] == "disconnected"
            wait_for(disconnected)
    with controller(store, config) as (_, url, _, _):
        repeated = post(url, route, headers, {"submission_key": "restart"})
        require(repeated["id"] == job["id"], "retry created another job")
        result = terminal(url, job, "completed")
        require(result["result_tag"] == "DiffPgmOut", str(result))
    launches = verify_starts(store, job, started, 1, before.id if before else None)
    return {"job": result["id"], "container": launches[0], "starts": len(launches),
            "preserved_legacy_result": result["result_tag"]}


def denied_cancel(url, job, store, headers):
    path = f"/v1/jobs/{job['id']}/cancel"
    before, resources = store.records(), inventory()
    with build_opener(ProxyHandler({})).open(url + "/", timeout=5) as response:
        page = response.read().decode()
    browser = re.search(r'name="cti-browser-token" content="([^"]+)"', page)[1]
    for method, supplied, expected in (
        ("POST", {}, 401),
        ("POST", {"Authorization": "Bearer " + browser, "Origin": "https://foreign.example"}, 403),
        ("POST", {"Authorization": "Bearer " + browser, "Origin": url, "Sec-Fetch-Site": "same-origin"}, 403),
        ("POST", {**headers, "Origin": url}, 403),
        ("GET", {"Sec-Purpose": "prefetch"}, 405),
        ("HEAD", {}, 405),
    ):
        status, _ = request(url, method, path, headers=supplied)
        require(status == expected, f"unexpected cancellation route status {status}")
    require(before == store.records() and resources == inventory(), "a denied cancel changed domain state")


def check_cancel_pending(output, worker):
    store, config, headers = setup(output, worker.image)
    with controller(store, config, hold="before_poll") as (_, url, marker, release):
        wait_for(marker.exists)
        job, _, started = submit(url, headers, "cancel-pending")
        denied_cancel(url, job, store, headers)
        asked = post(url, f"/v1/jobs/{job['id']}/cancel", headers)
        require(asked["state"] == "cancel_requested", "Cancellation was confirmed before reconciliation")
        release.touch()
        result = terminal(url, job, "cancelled")
    verify_starts(store, job, started, 0)
    return result


def check_in_flight(output, worker, mode):
    store, config, headers = setup(output, worker.image, slow=True)
    with controller(store, config) as (_, url, _, _):
        job, _, started = submit(url, headers, mode, slow=True)
        partial = store.root / "docker-work" / job["id"] / "output/partial.stdout"
        errors = partial.with_name("partial.stderr")
        wait_for(lambda: partial.is_file() and CHILD in partial.read_bytes()
                 and errors.is_file() and STDERR in errors.read_bytes(), 18)
        container = named_worker(worker, store, job)
        require(container is not None and container.state == "running", "child did not start in the bound worker")
        expected = {"timed_out": "timed_out", "cancel": "cancelled", "loss": "incomplete"}[mode]
        if mode == "cancel":
            asked = post(url, f"/v1/jobs/{job['id']}/cancel", headers)
            require(asked["state"] == "cancel_requested", "running cancellation skipped its request state")
        elif mode == "loss":
            worker.cli("container", "rm", "--force", container.id)
        result = terminal(url, job, expected, "worker_lost" if mode == "loss" else None)
        manifest = read_json(url, f"/v1/attempts/{job['attempt_id']}/artifacts")
        entries = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
        require(CHILD in store.read_object(entries["partial.stdout"]), "partial phase stdout was lost")
        require(STDERR in store.read_object(entries["partial.stderr"]), "partial phase stderr was lost")
        require(read_json(url, f"/v1/runs/{job['run_id']}")["totals"] is None, "incomplete work was counted")
    verify_starts(store, job, started, 1, container.id)
    return {"state": result["state"], "preserved_partial_stdout": True, "preserved_partial_stderr": True, "container": container.id}


def check_stock_timeout(output, worker):
    store, config, headers = setup(output, worker.image, slow=True, phase_timeout=True)
    with controller(store, config) as (_, url, _, _):
        job, _, started = submit(url, headers, "stock-timeout", slow=True)
        result = terminal(url, job, "completed")
        require(result["result_tag"] == "LongExec", str(result))
        require(read_json(url, f"/v1/runs/{job['run_id']}")["totals"] == [1, 0, 1], "missing stock timeout verdict")
    verify_starts(store, job, started, 1)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep dispatch validation state outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    worker.preflight(uuid.uuid4().hex)
    before = inventory()
    results = {}
    for key in ("before_create", "after_create", "after_start"):
        results[key] = check_restart(output / key, worker, key)
        print(f"Passed restart at {key}", flush=True)
    results["cancel_pending"] = check_cancel_pending(output / "cancel-pending", worker)
    print("Passed cancellation before start and route denials", flush=True)
    for mode in ("cancel", "loss", "timed_out"):
        results[mode] = check_in_flight(output / mode, worker, mode)
        print(f"Passed in-flight {mode} with retained partial output", flush=True)
    results["stock_timeout"] = check_stock_timeout(output / "stock-timeout", worker)
    print("Passed stock Test Manager timeout with LongExec", flush=True)
    require(before == inventory(), "The check left or removed unexpected Docker resources")
    results["resources_restored"] = True
    (output / "receipt.json").write_text(json.dumps(results, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
