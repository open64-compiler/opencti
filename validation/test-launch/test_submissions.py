"""Check durable browser routing and H20 collection without a physical GPU."""

import json
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cti.backends import h20_worker
from cti.catalog import Catalog
from cti.launch_h20 import H20Launch
from cti.remote_gpu import RemoteGpu
from cti.serve import make_server
from cti.store import Store, atomic_write, canonical
from cti.test_launcher import ACTIVE
from validation.phase5.test_remote_gpu import Backend

TEST = "CUDA/h20/gemm"
SECOND_TEST = "DSL/smoke/softmax"
COMPILER = "cuda-12.8"


class FixtureGateway(Backend):
    def __init__(self, store):
        super().__init__(store)
        self.drop = self.lose_ack = False
        self.bad_fetch = None
        self.packet = None

    def request(self, request):
        if (request["operation"] == "get" and self.snapshot is not None
                and self.snapshot["reservation_id"] != request["reservation_id"]):
            return {"ok": False, "error": {"code": "not_found", "message": "missing"}}
        reply = super().request(request)
        if request["operation"] == "submit":
            self.snapshot.update(state="queued", allocation="unconfirmed")
            reply["reservation"] = self.snapshot.copy()
        elif request["operation"] == "cancel":
            self.snapshot.update(state="cancelled", allocation="released", cancel_requested=True)
            reply["reservation"] = self.snapshot.copy()
        return reply

    def transfer(self, plan, action, *args, data=b""):
        result = super().transfer(plan, action, *args, data=data)
        if action == "stage":
            self.packet = json.loads(data)
            self.files["gpu.json"] = canonical({**json.loads(self.files["gpu.json"]),
                                                "node": self.packet["settings"]["expected_node"]})
        return result


class WebSubmissionTests(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name)
        self.store = Store.create(self.root / "state")
        entry = self.root / "run.sh"
        entry.write_text("#!/bin/sh\n: > compare.results\n")
        entry.chmod(0o700)
        baseline = self.root / "expected.out"
        baseline.write_bytes(b"original expected result\n")
        self.configuration = self.root / "h20.json"
        self.spec = {
            "schema": "opencti.h20-launch/v1",
            "default_machine": "west",
            "machines": {
                name: {"label": "H20 " + name.title(), "host": "ssh-" + name,
                       "node": "node-" + name, "profile": "profile-" + name, "staging": "/staging/" + name,
                       "minutes": 2, "toolchains": {COMPILER: {"label": "CUDA 12.8", "nvcc": "/cuda/bin/nvcc"}}}
                for name in ("east", "west")
            },
            "tests": {test: {"source": str(self.root), "entry": entry.name, "inputs": [entry.name, baseline.name],
                             **({"baseline_inputs": [baseline.name]} if test == TEST else {}),
                             "targets": {name: [COMPILER] for name in ("east", "west")}}
                      for test in (TEST, SECOND_TEST)},
        }
        atomic_write(self.configuration, canonical(self.spec), mode=0o600)
        self.backends = {spec["host"]: FixtureGateway(self.store) for spec in self.spec["machines"].values()}
        self.close_server = self.use_server()

    def use_server(self, *, demo_state=None):
        if demo_state is None:
            with patch("cti.launch_h20.RemoteGpu", return_value=RemoteGpu(self.store, self.backends.__getitem__)):
                self.server = make_server(0, self.store.root, enable_launcher=True, h20_launch_config=self.configuration)
        else:
            with patch("cti.launch_h20.RemoteGpu", side_effect=AssertionError("demo must not initialize a remote runner")):
                self.server = make_server(0, self.store.root, demo_launch_state=demo_state)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        server = self.server
        worker = Thread(target=server.serve_forever)
        worker.start()
        closed = False

        def close():
            nonlocal closed
            if not closed:
                server.shutdown()
                worker.join()
                server.server_close()
                closed = True

        self.addCleanup(close)
        return close

    def request(self, path, body=None, origin=None, expected=200):
        policy = self.server.intent_policy
        headers = {"Authorization": "Bearer " + policy.browser_token, "X-CTI-Intent": policy.browser_intent,
                   "Content-Type": "application/json", "Origin": origin or self.origin}
        request = Request(self.origin + path, canonical(body) if body is not None else None, headers=headers)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.status, expected)
            if response.headers["Content-Type"].startswith("text/html"):
                return response.read().decode()
            payload = json.load(response)
            return payload["data" if expected == 200 else "error"]

    def wait_job(self, path, condition):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            job, = self.request(path)["jobs"]
            if condition(job):
                return job
            time.sleep(.2)
        self.fail(f"Job did not reach the expected state: {job}")

    def test_machine_selection_pins_route_and_reports_slurm_results(self):
        catalog = self.request("/v1/test-launch/catalog")
        self.assertEqual([target["id"] for target in catalog["machines"]], ["local", "east", "west", "riscv-ssh"])
        test, = [item for item in catalog["tests"] if item["id"] == TEST]
        self.assertEqual({choice["machine"] for choice in test["choices"]}, {"east", "west"})
        alternate = next(item for item in catalog["tests"] if item["id"] == SECOND_TEST)
        self.assertEqual({choice["machine"] for choice in alternate["choices"]}, {"east", "west"})
        self.assertEqual({item["code"] for item in alternate["checks"]}, {"registered_slurm_recipe"})
        with urlopen(self.origin + "/all-tests?source=catalog&q=softmax", timeout=10) as response:
            overview = response.read().decode()
        self.assertIn(f'data-test-id="{SECOND_TEST}"', overview)
        self.assertIn("No result", overview)

        route = "/v1/test-launch/submissions"
        ticket = "2" * 32
        payload = {"request_id": ticket, "machine": "west", "compiler": COMPILER, "tests": [TEST],
                   "optimization": "2", "flags": "-lineinfo"}
        denied = self.request(route, payload, origin="https://outside.invalid", expected=403)
        self.assertEqual(denied["code"], "invalid_origin")
        invalid = self.request(route, {**payload, "machine": "unknown"}, expected=409)
        self.assertEqual(invalid["code"], "compiler_unavailable")
        bad_flags = self.request(route, {**payload, "flags": "--compiler-bindir=/tmp"}, expected=400)
        self.assertEqual(bad_flags["code"], "invalid_launch")
        rejected = self.request(route, {**payload, "argv": ["unexpected"]}, expected=400)
        self.assertEqual(rejected["code"], "invalid_selection")
        response = self.request(route, payload)
        self.assertEqual(self.request(route, {**payload, "machine": "east"}, expected=409)["code"], "request_changed")
        self.assertEqual(self.request(route, payload)["jobs"][0]["run_id"], response["jobs"][0]["run_id"])

        status = route + "/" + ticket
        west = self.backends["ssh-west"]
        queued = self.wait_job(status, lambda job: job["slurm_job"] == "41")
        self.assertEqual((queued["machine"], queued["state"]), ("H20 West", "queued"))
        self.assertFalse(self.backends["ssh-east"].calls)
        self.assertEqual(west.packet["settings"]["expected_node"], "node-west")
        self.assertEqual(west.packet["settings"]["compiler_flags"], ["-O2", "-lineinfo"])
        matrix = "/run-matrix?view=times&submission=" + ticket
        page = self.request(matrix)
        self.assertIn("H20 West · Slurm 41", page)
        self.assertIn("data-refresh", page)

        self.close_server()
        self.close_server = self.use_server()
        west.snapshot.update(state="running", allocation="held")
        self.wait_job(status, lambda job: job["state"] == "running")
        west.snapshot.update(state="completed", allocation="released", slurm={"job_id": "41", "exit_code": 0})
        finished = self.wait_job(status, lambda job: job["state"] not in ACTIVE)
        self.assertEqual(finished["totals"], [1, 1, 0])
        common = "/v1/execution-providers/slurm/jobs/" + ticket
        job = self.request(common)
        self.assertEqual(job["state"], "completed")
        slurm, = job["children"]
        self.assertEqual(slurm["lifecycle"], {"submission": "accepted", "execution": "completed",
                                               "transfer": "verified", "publication": "verified",
                                               "reservation_id": west.snapshot["reservation_id"]})
        received = self.request(common + "/results")
        self.assertEqual(received["state"], "verified")
        self.assertEqual(received["children"][0]["attempts"][0]["verdict"], "passed")

        self.assertEqual(west.calls.count("submit"), 1)
        page = self.request(matrix)
        self.assertIn("1 / 1 passed", page)
        self.assertIn("Current store · H20 West", page)
        self.assertNotIn("data-refresh", page)
        catalog = Catalog(self.store)
        attempt, = catalog.items["attempt"].values()
        self.assertEqual(attempt["test"], TEST)
        self.assertEqual(attempt["remote"]["job_id"], "41")
        self.assertIn("stdout.log", [entry["path"] for entry in catalog.manifests[attempt["id"]]["entries"]])

        regression = self.request(route, {**payload, "request_id": "3" * 32})
        regression_status = route + "/" + regression["id"]
        self.wait_job(regression_status, lambda job: job["slurm_job"] == "41")
        observation = json.loads(west.files["result.json"])
        west.files["result.json"] = canonical({**observation, "verdict": "failed", "tag": "DiffPgmOut", "returncode": 1})
        west.files["payload/compare.results"] = b"numerical mismatch"
        west.snapshot.update(state="failed", allocation="released", slurm={"job_id": "41", "exit_code": 1})
        failed = self.wait_job(regression_status, lambda job: job["state"] not in ACTIVE)
        self.assertEqual(failed["totals"], [1, 0, 1])
        history = self.request("/run-matrix?view=times")
        self.assertIn('<td class="regressed">', history)
        self.assertIn("?run=" + failed["run_id"] + "&amp;include=failed#attempts", history)


    def test_common_slurm_operations_cancel_and_collect_the_original_reservation(self):
        base = "/v1/execution-providers/slurm"
        self.assertEqual(set(self.request("/v1/execution-providers")["providers"]), {"local-docker", "ssh", "slurm"})
        self.assertTrue(self.request(base + "/capabilities")["operations"]["cancel"])
        check = self.request(base + "/check", {"machine": "west", "compiler": COMPILER})
        self.assertEqual(check["status"]["code"], "allocation_required")
        ticket = "7" * 32
        selection = {"request_id": ticket, "machine": "west", "compiler": COMPILER, "tests": [TEST]}
        denied = self.request(base + "/jobs", selection, origin="https://outside.invalid", expected=403)
        self.assertEqual(denied["code"], "invalid_origin")
        started = self.request(base + "/jobs", selection)
        old_url = "/v1/test-launch/submissions/" + ticket
        self.wait_job(old_url, lambda job: job["slurm_job"] == "41")

        job_url = base + "/jobs/" + ticket
        self.assertEqual(self.request(job_url)["children"][0]["run_id"], started["children"][0]["run_id"])
        self.assertEqual(self.request(job_url + "/results")["state"], "pending")
        self.request("/v1/execution-providers/local-docker/jobs/" + ticket, expected=404)
        self.request(job_url + "/cancel", {})
        self.wait_job(old_url, lambda job: job["state"] == "cancelled")
        self.assertEqual(self.request(job_url)["state"], "cancelled")
        self.assertEqual(self.request(job_url + "/results")["children"][0]["attempts"][0]["verdict"], "cancelled")
        self.assertEqual(self.backends["ssh-west"].calls.count("submit"), 1)
        self.assertIn("cancel", self.backends["ssh-west"].calls)

    def failed_h20_attempt(self, test, ticket):
        submissions = "/v1/test-launch/submissions"
        self.request(submissions, {"request_id": ticket, "machine": "west", "compiler": COMPILER, "tests": [test]})
        url = submissions + "/" + ticket
        self.wait_job(url, lambda job: job["slurm_job"] == "41")
        backend = self.backends["ssh-west"]
        observation = json.loads(backend.files["result.json"])
        backend.files["result.json"] = canonical({**observation, "verdict": "failed", "tag": "DiffPgmOut", "returncode": 1})
        backend.files["payload/compare.results"] = b"numerical mismatch"
        backend.snapshot.update(state="failed", allocation="released", slurm={"job_id": "41", "exit_code": 1})
        finished = self.wait_job(url, lambda job: job["state"] == "completed")
        catalog = Catalog(self.store)
        capture, = [attempt for attempt in catalog.items["attempt"].values() if attempt["run_id"] == finished["run_id"]]
        self.assertEqual(capture["status"], "failed")
        self.assertTrue(capture["h20_replay"])
        return capture["id"], finished["run_key"]

    def test_h20_replay_diagnostics_name_missing_baseline_and_required_files(self):
        legacy, _ = self.failed_h20_attempt(SECOND_TEST, "8" * 32)
        legacy_url = f"/v1/attempts/{legacy}/h20-replay"
        self.assertIn("original baseline declaration", self.request(legacy_url)["problems"][0])
        blocked = self.request(legacy_url, {"request_id": "9" * 32}, expected=409)
        self.assertEqual(blocked["code"], "h20_replay_blocked")

        capture, key = self.failed_h20_attempt(TEST, "a" * 32)
        url = f"/v1/attempts/{capture}/h20-replay"
        self.assertEqual(self.request(url), {"ready": True, "problems": []})
        _, _, plan = RemoteGpu(self.store).records_for(key)
        packet = self.store.object_file(plan["packet_sha256"])
        raw = packet.read_bytes()
        packet.unlink()
        try:
            blocked = self.request(url)
            self.assertFalse(blocked["ready"])
            self.assertIn("Unavailable baseline: expected.out", blocked["problems"])
            self.assertIn("Unavailable required input: run.sh", blocked["problems"])
            refused = self.request(url, {"request_id": "b" * 32}, expected=409)
            self.assertIn("Unavailable baseline: expected.out", refused["message"])
        finally:
            packet.write_bytes(raw)
        self.assertEqual(self.backends["ssh-west"].calls.count("submit"), 2)

    def test_h20_replay_button_endpoint_queues_one_new_attempt_from_retained_inputs(self):
        original, key = self.failed_h20_attempt(TEST, "c" * 32)
        url = f"/v1/attempts/{original}/h20-replay"
        html = self.request("/")
        self.assertIn('id="h20-replay-submit"', html)
        self.assertIn('id="h20-replay-problems"', html)
        self.assertEqual(self.request(url), {"ready": True, "problems": []})
        context = self.request(f"/v1/attempts/{original}/preservation")["evidence"]
        self.assertEqual(context["harness"], "registered-script")
        self.assertEqual(context["replay"], "provider_replay")
        self.assertEqual([item["name"] for item in context["context"]["baseline"]["references"]], ["expected.out"])
        runner = RemoteGpu(self.store)
        _, _, plan = runner.records_for(key)
        (self.root / "expected.out").unlink()
        ticket = "d" * 32
        self.assertEqual(self.request(url, {"request_id": ticket}, origin="https://outside.invalid",
                                      expected=403)["code"], "invalid_origin")
        self.assertEqual(self.request(url, {"request_id": ticket, "host": "external"}, expected=400)["code"],
                         "invalid_selection")
        with patch.object(H20Launch, "replay_machine", return_value=None):
            self.assertFalse(self.request(url)["ready"])
            self.assertIn("must be approved", self.request(url, {"request_id": ticket}, expected=409)["message"])
        submitted = self.request(url, {"request_id": ticket})
        job, = submitted["jobs"]
        self.assertEqual(self.request(url, {"request_id": ticket})["jobs"][0]["run_key"], job["run_key"])
        _, _, replay = runner.records_for(job["run_key"])
        self.assertEqual(replay["replay_of"], key)
        self.assertNotEqual(replay["reservation_id"], plan["reservation_id"])
        self.assertEqual(replay["packet_sha256"], plan["packet_sha256"])
        self.assertEqual(runner.status(key)["tag"], "DiffPgmOut")
        self.wait_job("/v1/test-launch/submissions/" + ticket, lambda job: job["slurm_job"] == "41")
        self.assertEqual(self.backends["ssh-west"].calls.count("submit"), 2)
        self.assertFalse(self.backends["ssh-east"].calls)

    def test_demo_submissions_use_the_example_store_and_show_regressions(self):
        self.close_server()
        demo = Store.create(self.root / "demo")
        self.close_server = self.use_server(demo_state=demo.root)
        self.assertIn('href="/launch"', self.request("/"))
        catalog = self.request("/v1/test-launch/catalog")
        self.assertTrue(catalog["demo"])
        self.assertEqual(catalog["default_machine"], "demo")
        self.assertEqual([machine["id"] for machine in catalog["machines"]], ["demo", "riscv-ssh"])
        self.assertGreaterEqual(len(catalog["tests"]), 3)

        groups = "/v1/test-launch/groups"
        sample, = self.request(groups)["groups"]
        self.assertEqual(sample["name"], "AI Optimization")
        self.assertEqual([test.rsplit("/", 1)[1] for test in sample["tests"]], ["gemm", "mla", "softmax_strict"])
        extra_group = {"request_id": "5" * 32, "name": "A subset", "tests": sample["tests"][:2]}
        self.request(groups, extra_group)

        route = "/v1/test-launch/submissions"
        body = {"request_id": "6" * 32, "machine": "demo", "compiler": "demo-baseline", "tests": sample["tests"]}
        self.assertEqual(self.request(route, {**body, "machine": "west"}, expected=409)["code"], "compiler_unavailable")
        self.assertEqual(self.request(route, {**body, "optimization": "2"}, expected=400)["code"], "invalid_demo_selection")
        self.request(route, body)
        baseline_status = route + "/" + body["request_id"]
        self.wait_job(baseline_status, lambda job: job["state"] == "running")
        self.close_server()
        self.close_server = self.use_server(demo_state=demo.root)
        baseline = self.wait_job(baseline_status, lambda job: job["state"] == "completed")
        self.assertEqual(baseline["totals"], [3, 3, 0])
        self.assertTrue(baseline["results"].startswith("/sources/1/?run="))
        self.assertEqual(len(self.request(groups)["groups"]), 2)

        candidate_body = {**body, "request_id": "7" * 32, "compiler": "demo-candidate"}
        self.request(route, candidate_body)
        candidate = self.wait_job(route + "/" + candidate_body["request_id"], lambda job: job["state"] == "completed")
        self.assertEqual(candidate["totals"], [3, 2, 1])
        self.assertEqual(self.request("/sources/1/v1/runs/" + candidate["run_id"])["options"], {"Mode": "Simulated"})
        matrix = self.request("/run-matrix?view=times")
        self.assertIn("Example results · Demo laptop", matrix)
        self.assertIn('<td class="regressed">', matrix)
        self.assertIn(candidate["results"].replace("&", "&amp;"), matrix)
        self.assertEqual(self.store.records(), [])
        self.assertFalse(any(backend.calls for backend in self.backends.values()))

    def test_named_groups_survive_restart_without_submitting_tests(self):
        self.assertEqual(self.request("/v1/test-launch/catalog")["default_machine"], "west")
        route = "/v1/test-launch/groups"
        body = {"request_id": "5" * 32, "name": " AI Optimization ", "tests": [SECOND_TEST, TEST]}
        denied = self.request(route, body, origin="https://outside.invalid", expected=403)
        self.assertEqual(denied["code"], "invalid_origin")
        bad = self.request(route, {**body, "tests": ["CUDA/h20/unregistered"]}, expected=409)
        self.assertEqual(bad["code"], "test_unavailable")
        group = self.request(route, body)
        self.assertEqual(group, {"id": body["request_id"], "name": "AI Optimization", "tests": sorted(body["tests"])})
        self.assertEqual(self.request(route, {**body, "tests": [TEST, SECOND_TEST]}), group)
        changed = self.request(route, {**body, "tests": [TEST]}, expected=409)
        self.assertEqual(changed["code"], "request_changed")
        duplicate = self.request(route, {**body, "request_id": "6" * 32, "name": "ai optimization"}, expected=409)
        self.assertEqual(duplicate["code"], "group_exists")
        self.close_server()
        self.close_server = self.use_server()
        self.assertEqual(self.request(route), {"groups": [group]})
        self.assertFalse(any(backend.calls for backend in self.backends.values()))

    def test_h20_worker_rejects_unapproved_options_before_running_tools(self):
        work = self.root / "worker"
        work.mkdir()
        packet = canonical({"schema": h20_worker.PACKET, "settings": {"compiler_flags": ["--unapproved"]}})
        (work / "packet.json").write_bytes(packet)
        with patch.dict("os.environ", {"SLURM_JOB_ID": "42"}), patch.object(
                h20_worker, "inventory") as inventory, patch.object(h20_worker.subprocess, "run") as launch:
            with self.assertRaisesRegex(ValueError, "approved CUDA"):
                h20_worker.execute(work, h20_worker.digest(packet))
        inventory.assert_not_called()
        launch.assert_not_called()

    def test_wrong_slurm_node_rejected_before_using_the_gpu(self):
        with patch.dict("os.environ", {"SLURMD_NODENAME": "node-east"}), patch.object(h20_worker.subprocess, "check_output") as command:
            with self.assertRaisesRegex(ValueError, "outside the selected H20 target"):
                h20_worker.inventory({"expected_node": "node-west"})
            command.assert_not_called()
