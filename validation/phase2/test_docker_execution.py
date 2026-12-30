"""Exercise the configured P2-01 routes on a real loopback listener."""

import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

from cti.backends.docker import Container, DockerWorker, WorkerError
from cti.docker_jobs import ACTIVE
from cti.serve import make_server
from cti.snapshots import Entry, archive_entries, file_bytes, pack
from cti.store import Store, sha256
from validation.phase1.test_local_service import HTTPHarness

IMAGE = "sha256:" + "a" * 64
CONTRACT = Path(__file__).with_name("contracts") / "local-docker-execution-v1.schema.json"


class DockerExecutionTests(HTTPHarness, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.create(self.root / "state")
        self.config = self.root / "docker.json"
        self.token = "x" * 32
        self.config.touch(mode=0o600)
        self.config.write_text(json.dumps({"image_id": IMAGE, "client_token": self.token}))
        self.server = self.start_server(make_server(0, self.store.root, docker_config=self.config))
        policy = self.server.intent_policy
        self.native = {"Authorization": "Bearer " + self.token}
        self.browser = {
            "Authorization": "Bearer " + policy.browser_token, "Origin": policy.origin,
            "X-CTI-Intent": policy.browser_intent, "Sec-Fetch-Site": "same-origin",
        }
        schema = json.loads(CONTRACT.read_text())
        Draft202012Validator.check_schema(schema)
        self.contract = Draft202012Validator(schema)

    def json_call(self, method, path, credentials, payload=None):
        body = json.dumps(payload) if payload is not None else None
        status, _, result = self.call(
            self.server, method, path, {**credentials, "Content-Type": "application/json"}, body,
        )
        if result is not None:
            self.contract.validate(result)
        return status, result

    def plan(self):
        status, plan = self.json_call("POST", "/v1/run-plans", self.native, {"case": "FT03"})
        self.assertEqual(status, 200)
        return plan["data"]

    def submit(self, plan, key, credentials=None):
        return self.json_call("POST", f"/v1/run-plans/{plan['id']}/submissions",
                              self.native if credentials is None else credentials, {"submission_key": key})

    def test_api01_and_api03_denials_do_not_plan_or_dispatch(self):
        routes = [("/v1/run-plans", {"case": "FT03"}),
                  (f"/v1/run-plans/{self.plan()['id']}/submissions", {"submission_key": "deny"}),
                  ("/v1/jobs/" + "e" * 64 + "/cancel", None)]
        original = {path.relative_to(self.root): path.read_bytes()
                    for path in self.root.rglob("*") if path.is_file()}
        denied = [
            ({}, 401), ({"Authorization": "Bearer wrong"}, 401),
            ({**self.browser, "Origin": "https://foreign.example"}, 403),
            ({**self.browser, "Sec-Fetch-Site": "cross-site"}, 403),
            ({**self.browser, "X-CTI-Intent": "wrong"}, 403),
            ({key: value for key, value in self.browser.items() if key != "Origin"}, 403),
            ({key: value for key, value in self.browser.items() if key != "X-CTI-Intent"}, 403),
            ({**self.native, "Origin": self.browser["Origin"]}, 403),
            ({**self.native, "Sec-Fetch-Site": "same-origin"}, 403),
        ]
        with patch.object(DockerWorker, "preflight") as preflight:
            for route, payload in routes:
                for headers, expected in denied:
                    with self.subTest(route=route, expected=expected):
                        status, _ = self.json_call("POST", route, headers, payload)
                        self.assertEqual(status, expected)
                for method in ("GET", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"):
                    status, _ = self.json_call(method, route, {**self.browser, "Sec-Purpose": "prefetch"})
                    self.assertEqual(status, 405)
                if payload is not None:
                    status, _, _ = self.call(self.server, "POST", route,
                                             {**self.native, "Content-Type": "application/json"}, b'{"x":0,"x":1}')
                    self.assertEqual(status, 400)
            self.assertEqual(self.submit({"id": "f" * 64}, "unknown")[0], 404)
            self.assertEqual(self.json_call("POST", routes[1][0], self.native,
                                            {"submission_key": "path", "command": ["bash"]})[0], 400)
            preflight.assert_not_called()
        retained = {path.relative_to(self.root): path.read_bytes()
                    for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(original, retained)
        self.assertEqual([row["kind"] for row in self.store.records()], ["pin"])

    def test_prerequisites_leave_planning_and_browsing_available(self):
        expected = ("docker_unavailable", "image_unavailable", "incompatible_image", "worker_prerequisite")
        for code in expected:
            with self.subTest(code=code), patch.object(DockerWorker, "preflight", side_effect=WorkerError(code, code)):
                plan = self.plan()
                status, body = self.submit(plan, code)
                self.assertEqual((status, body["error"]["code"]), (503, code))
                self.assertEqual(self.call(self.server, "GET", "/v1/campaigns")[2]["data"]["total"], 0)
        self.assertEqual([row["kind"] for row in self.store.records()], ["pin"])

    def test_real_routes_commit_one_attempt_and_preserve_legacy_verdict(self):
        used_master = b"expected\n"
        containers = {}

        def create(name, owner, scope, command, mounts, timeout):
            self.assertEqual((command[0], timeout), ("/bin/bash", 30))
            self.assertIn("/usr/bin/python3 /opt/cti/bin/TM.py", " ".join(command))
            self.assertNotIn("/usr/bin/perl", " ".join(command))
            self.assertEqual([(target, ro) for _, target, ro in mounts],
                             [("/cti-input", True), ("/cti-output", False)])
            entries = archive_entries((mounts[0][0] / "inputs.tar").read_bytes())
            self.assertEqual(file_bytes(entries, "groups/Regression/FT03/Masters/output_mismatch.out"),
                             b"expected\n")
            containers[owner] = (Container(owner, "created", 0), mounts[1][0])

        def start(container):
            _, output = containers[container.id]
            packet = pack({
                "work/Regression/FT03/output_mismatch.compile.sh": Entry(0o755, b"opencc output_mismatch.c\n"),
                "work/Regression/FT03/output_mismatch.run.sh": Entry(0o755, b"./output_mismatch\n"),
                "work/Regression/FT03/output_mismatch.result": Entry(0o644, b"DiffPgmOut\n"),
                "work/Regression/FT03/output_mismatch.out": Entry(0o644, b"actual\n"),
                "used-master.out": Entry(0o644, used_master),
                "summary.log": Entry(0o644, b"# TOTAL TESTS=1, PASS=0, FAIL=1, RUNNING=0\n# End Time was now\n"),
            })
            (output / "results.tar").write_bytes(packet)
            (output / "results.sha256").write_text(sha256(packet) + "\n")
            containers[container.id] = (Container(container.id, "exited", 0), output)

        def finish(job):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                _, result = self.json_call("GET", f"/v1/jobs/{job['id']}", {})
                if result["data"]["state"] not in ACTIVE:
                    return result["data"]
                time.sleep(0.03)
            self.fail("the controller did not publish the job")

        plan = self.plan()
        with patch.object(DockerWorker, "preflight", return_value="Open64 Compiler Suite: Version 5.0") as probe, \
                patch.object(DockerWorker, "engine_id", return_value="test-engine"), \
                patch.object(DockerWorker, "inspect", side_effect=lambda name, owner, scope, identifier:
                             containers.get(owner, (None, None))[0]), \
                patch.object(DockerWorker, "create", side_effect=create) as created, \
                patch.object(DockerWorker, "start", side_effect=start) as started, \
                patch.object(DockerWorker, "logs", return_value=(b"stock Test Manager", b"")), \
                patch.object(DockerWorker, "remove", side_effect=lambda container: containers.pop(container.id)):
            status, response = self.submit(plan, "local-key", self.browser)
            self.assertEqual(status, 200)
            job = response["data"]
            finished = finish(job)
            self.assertEqual((finished["state"], finished["result_tag"]), ("completed", "DiffPgmOut"))
            self.assertEqual(finished["collection"]["state"], "acknowledged")
            self.assertEqual(self.submit(plan, "local-key")[1]["data"], finished)
            probe.assert_called_once()
            created.assert_called_once()
            started.assert_called_once()
            used_master = b"some other master\n"
            blocked = finish(self.submit(plan, "different-master")[1]["data"])
            self.assertEqual((blocked["state"], blocked["result_tag"]), ("incomplete", None))
            self.assertEqual(blocked["execution"]["state"], "completed")
            self.assertEqual(blocked["collection"]["state"], "incomplete")
            self.assertEqual(blocked["error"]["code"], "baseline_unverified")
            self.assertEqual(set(containers), {blocked["id"]})
        _, _, response = self.call(self.server, "GET", f"/v1/runs/{job['run_id']}")
        self.assertEqual(response["data"]["totals"], [1, 0, 1])
        _, _, response = self.call(self.server, "GET", f"/v1/attempts/{job['attempt_id']}")
        self.assertEqual(response["data"]["raw_tag"], "DiffPgmOut")


class DockerPreflightTests(unittest.TestCase):
    def test_preflight_rejects_wrong_engine_or_image_and_missing_interpreter(self):
        worker = DockerWorker(IMAGE)
        image = {"Id": IMAGE, "Os": "linux", "Architecture": "amd64", "Config": {}}
        for engine, metadata, outcome, code in (
            ("linux/arm64", image, (0, b"", "exited"), "unsupported_engine"),
            ("linux/amd64", {**image, "Architecture": "arm64"}, (0, b"", "exited"), "incompatible_image"),
            ("linux/amd64", {**image, "Config": {"Volumes": {"/tmp/test": {}}}}, (0, b"", "exited"), "incompatible_image"),
            ("linux/amd64", image, (127, b"", "exited"), "worker_prerequisite"),
            ("linux/amd64", None, (0, b"", "exited"), "image_unavailable"),
        ):
            image_output = (subprocess.CalledProcessError(1, ["docker", "image", "inspect"])
                            if metadata is None else json.dumps([metadata]).encode())
            with self.subTest(code=code), patch.dict("os.environ", {"DOCKER_HOST": "", "DOCKER_CONTEXT": ""}), \
                    patch("cti.backends.docker.subprocess.check_output",
                          side_effect=["unix:///test-docker.sock", engine, image_output]), \
                    patch.object(worker, "run", return_value=outcome) as probe:
                with self.assertRaises(WorkerError) as error:
                    worker.preflight("test")
                self.assertEqual(error.exception.code, code)
                self.assertEqual(probe.call_count, int(code == "worker_prerequisite"))


if __name__ == "__main__":
    unittest.main()
