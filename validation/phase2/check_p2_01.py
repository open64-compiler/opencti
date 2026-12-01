"""Run the P2-01 control and prerequisites against a real local AMD64 Docker engine."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.docker_jobs import ACTIVE
from cti.store import Store
from validation.phase1.acceptance import read_json, service


@contextmanager
def open_controller(output, image, **inputs):
    output.mkdir(mode=0o700)
    store = Store.create(output / "state")
    token = secrets.token_urlsafe(32)
    config = output / "docker.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"image_id": image, "client_token": token, **inputs}) + "\n")
    with service(store, docker_config=config) as url:
        yield url, store, {"Authorization": "Bearer " + token}


def request(url, method, path, body=None, headers=None):
    address = urlsplit(url)
    connection = HTTPConnection(address.hostname, address.port, timeout=35)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None,
                           {**(headers or {}), "Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw) if raw else None
    finally:
        connection.close()


def inventory():
    return {resource: set(subprocess.check_output(["docker", resource, "ls", "-q", *options],
                                                text=True, timeout=10).splitlines())
            for resource, options in (("container", ["-a", "--no-trunc"]), ("volume", []))}


def negative_requests(url, store, credentials, submission):
    before = store.records()
    resources = inventory()
    observations = []
    for route, payload in (("/v1/run-plans", {"case": "FT03"}), (submission, {"submission_key": "negative"})):
        for method, headers, expected in (
            ("POST", {}, 401),
            ("POST", {**credentials, "Origin": "https://foreign.example"}, 403),
            ("GET", {"Sec-Purpose": "prefetch"}, 405),
            ("HEAD", {}, 405),
        ):
            status, _ = request(url, method, route, payload if method == "POST" else None, headers)
            if status != expected:
                raise RuntimeError(f"unexpected authorization result for {method} {route}: {status}")
            observations.append([method, route, status])
    if store.records() != before or inventory() != resources:
        raise RuntimeError("a denied request changed records or Docker resources")
    return observations


def check_prerequisite(output, image, expected):
    with open_controller(output, image) as (url, store, headers):
        status, plan = request(url, "POST", "/v1/run-plans", {"case": "FT03"}, headers)
        if status != 200 or read_json(url, "/v1/campaigns")["total"] != 0:
            raise RuntimeError("planning or browsing depends on the worker")
        route = f"/v1/run-plans/{plan['data']['id']}/submissions"
        status, response = request(url, "POST", route, {"submission_key": expected}, headers)
        if status != 503 or response["error"]["code"] != expected or any(row["kind"] != "pin" for row in store.records()):
            raise RuntimeError(f"wrong result for {expected}: {response}")
        return response["error"]["code"]


@contextmanager
def empty_image(platform):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w"):
        pass
    tag = "opencti-p201-check:" + uuid.uuid4().hex
    identifier = subprocess.check_output(
        ["docker", "import", "--platform", platform, "--message", tag, "-", tag],
        input=raw.getvalue(), timeout=30,
    ).decode().strip()
    try:
        yield identifier
    finally:
        subprocess.run(["docker", "image", "rm", tag], capture_output=True, check=True, timeout=15)


def run(output, image):
    worker = DockerWorker(image)
    worker.preflight(uuid.uuid4().hex)
    original = inventory()
    with open_controller(output / "control", image) as (url, store, headers):
        status, reply = request(url, "POST", "/v1/run-plans", {"case": "FT03"}, headers)
        if status != 200:
            raise RuntimeError(reply)
        plan = reply["data"]
        submission = f"/v1/run-plans/{plan['id']}/submissions"
        denied = negative_requests(url, store, headers, submission)
        body = {"submission_key": "p2-01-ft03"}
        status, reply = request(url, "POST", submission, body, headers)
        if status != 200:
            raise RuntimeError(reply)
        job = reply["data"]
        job_route = f"/v1/jobs/{job['id']}"
        deadline = time.monotonic() + 60
        while job["state"] in ACTIVE and time.monotonic() < deadline:
            time.sleep(0.1)
            job = read_json(url, job_route)
        run_view = read_json(url, f"/v1/runs/{job['run_id']}")
        attempt = read_json(url, f"/v1/attempts/{job['attempt_id']}")
        if (job["state"], attempt.get("raw_tag"), run_view["totals"]) != ("completed", "DiffPgmOut", [1, 0, 1]):
            raise RuntimeError({"job": job, "run": run_view})
        before_retry = store.records()
        if request(url, "POST", submission, body, headers) != (200, {"version": "v1", "data": job}):
            raise RuntimeError("repeated submission returned a different job")
        if store.records() != before_retry:
            raise RuntimeError("repeated submission wrote new records")
    checks = {}
    checks["missing_image"] = check_prerequisite(output / "missing-image", "sha256:" + "0" * 64, "image_unavailable")
    with empty_image("linux/arm64") as alternate:
        checks["wrong_architecture"] = check_prerequisite(output / "wrong-architecture", alternate, "incompatible_image")
    with empty_image("linux/amd64") as alternate:
        checks["missing_interpreter"] = check_prerequisite(output / "missing-interpreter", alternate, "worker_prerequisite")
    with patch.dict("os.environ", {"DOCKER_CONTEXT": "", "DOCKER_HOST": f"unix://{output}/missing.sock"}):
        checks["engine_unavailable"] = check_prerequisite(output / "offline", image, "docker_unavailable")
    if inventory() != original:
        raise RuntimeError("the check changed the container or volume inventory")
    return {"plan": plan, "job": job, "run": run_view, "attempt": attempt,
            "denied_requests": denied, "prerequisites": checks, "resources_restored": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="full ID of a native Open64 and Test Manager worker image")
    parser.add_argument("--output", required=True, type=Path, help="fresh private directory outside the checkout")
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep validation state outside the checkout")
    output.mkdir(mode=0o700)
    receipt = run(output, args.image)
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
