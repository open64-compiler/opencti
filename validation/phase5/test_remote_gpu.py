"""Failures at the reservation and artifact-transfer boundaries."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cti.catalog import Catalog
from cti.remote_gpu import RemoteGpu, TransportError, make_packet, verify_replay_packet
from cti.store import Store, StoreError, canonical, sha256


class Backend:
    def __init__(self, store):
        self.store = store
        self.calls = []
        self.files = {}
        self.snapshot = None
        self.drop = True
        self.bad_fetch = "slurm-41.out"
        self.lose_ack = True

    def request(self, request):
        operation = request["operation"]
        self.calls.append(operation)
        if operation == "submit":
            self.snapshot = {
                "reservation_id": request["reservation_id"], "profile": request["profile"],
                "state": "running", "allocation": "held", "cancel_requested": False,
                "slurm": {"job_id": "41", "exit_code": None}, "logs": {},
            }
            if self.drop:
                self.drop = False
                raise TransportError("client disconnected after the reservation was accepted")
        if self.snapshot is None:
            return {"ok": False, "error": {"code": "not_found", "message": "missing"}}
        return {"ok": True, "reservation": self.snapshot.copy()}

    def transfer(self, plan, action, *args, data=b""):
        self.calls.append((action, *args[:1]))
        if action == "stage":
            assert sha256(data) == plan["packet_sha256"] == args[0]
            evidence = {"inputs_sha256": args[0]}
            self.files = {
                "slurm-41.out": b"recorded output", "slurm-41.err": b"", "payload/compare.results": b"",
                "gpu.json": canonical({**evidence, "target": "cuda/sm_90", "slurm_job": "41"}),
                "result.json": canonical({**evidence, "verdict": "passed", "tag": "SuccessExec", "returncode": 0}),
            }
        elif action == "manifest":
            return canonical({"files": {name: {"size": len(self.files[name]), "sha256": sha256(self.files[name])}
                                        if name in self.files else None for name in json.loads(args[0])}})
        elif action == "fetch":
            if args[0] == self.bad_fetch:
                self.bad_fetch = None
                return b"corrupt"
            return self.files[args[0]]
        elif action == "ack":
            assert any(row["kind"] == "collection" and row["data"]["state"] == "acknowledged"
                       for row in self.store.records())
            if self.lose_ack:
                self.lose_ack = False
                raise TransportError("acknowledgement reply lost")
        elif action == "cleanup":
            self.files.clear()
        return b""


class RemoteGpuTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store.create(self.root / "state")
        src = self.root / "src"
        src.mkdir()
        script = src / "run.sh"
        script.write_text("#!/bin/sh\n: > compare.results\n")
        script.chmod(0o700)
        (src / "expected.out").write_bytes(b"original master\n")
        (src / "input.dat").write_bytes(b"original input\n")
        self.source = src
        self.packet = make_packet(src, ["run.sh", "expected.out", "input.dat"], "run.sh", [], [],
                                  "/opt/cuda/bin/nvcc", baseline_inputs=["expected.out"])
        self.backend = Backend(self.store)
        self.runner = RemoteGpu(self.store, lambda _: self.backend)
        self.plan = self.runner.prepare("one", self.packet, {
            "host": "local-fixture", "profile": "h20-pilot", "staging": "/fixture", "minutes": 2,
        })

    def records(self, kind):
        return [row for row in self.store.records() if row["kind"] == kind]

    def test_recover_transfer_and_ack_without_duplicate_job_or_event(self):
        self.assertEqual(self.runner.advance("one", "poll")["connection"], "not contacted")
        with self.assertRaisesRegex(ValueError, "requires verified local collection"):
            self.runner.cleanup("one")
        self.assertEqual(self.runner.advance("one", "submit")["connection"], "unknown")
        self.assertEqual(self.runner.advance("one", "poll")["reservation"]["state"], "running")
        self.runner.advance("one", "poll")
        self.assertEqual(len(self.records("event")), 1)
        self.backend.snapshot.update(state="completed", allocation="released",
                                     slurm={"job_id": "41", "exit_code": 0})
        self.assertEqual(self.runner.advance("one", "poll")["collection"], "pending")
        self.assertFalse(self.records("manifest"))
        lost = self.runner.advance("one", "poll")
        self.assertEqual(lost["remote_ack"], "pending")
        final = self.runner.advance("one", "poll")
        self.assertEqual(final["remote_ack"], "acknowledged")
        self.assertEqual(self.backend.calls.count("submit"), 1)
        self.assertEqual(self.backend.calls.count(("fetch", "gpu.json")), 1)
        self.assertEqual(len(self.records("event")), 2)
        self.assertEqual(len(self.records("collection")), 1)
        self.assertEqual(final["verdict"], "passed")
        self.runner.cleanup("one")
        self.assertFalse(self.backend.files)
        self.assertEqual(Catalog(self.store).lookup("attempt", final["attempt_id"])["remote"]["job_id"], "41")
        replay = self.runner.replay("one", "two")
        self.assertNotEqual(replay["reservation_id"], self.plan["reservation_id"])
        self.assertEqual(replay["packet_sha256"], self.plan["packet_sha256"])

    def collect_attempt(self, key, raw):
        self.backend.drop = self.backend.lose_ack = False
        self.backend.bad_fetch = None
        self.backend.snapshot = None
        plan = self.runner.prepare(key, raw, {
            "host": "local-fixture", "profile": "h20-pilot", "staging": "/fixture", "minutes": 2,
        })
        self.runner.advance(key, "submit")
        self.backend.snapshot.update(state="completed", allocation="released",
                                     slurm={"job_id": "41", "exit_code": 0})
        self.assertEqual(self.runner.advance(key, "poll")["remote_ack"], "acknowledged")
        return plan

    def test_legacy_or_incomplete_inventory_cannot_prepare_replay(self):
        variants = [
            ("legacy", "original baseline declaration", lambda item: item.pop("replay")),
            ("missing-baseline", "missing baseline: expected.out",
             lambda item: item["files"].pop("expected.out")),
            ("missing-input", "missing required input: input.dat",
             lambda item: item["files"].pop("input.dat")),
            ("wrong-baseline", "integrity verification for baseline: expected.out",
             lambda item: item["files"]["expected.out"].update(data=base64.b64encode(b"different").decode())),
            ("missing-launcher", "missing required input: run.sh", lambda item: item["files"].pop("run.sh")),
        ]
        for key, error, alter in variants:
            with self.subTest(key=key):
                packet = json.loads(self.packet)
                alter(packet)
                self.collect_attempt(key, canonical(packet))
                calls = self.backend.calls[:]
                with self.assertRaisesRegex(ValueError, error):
                    self.runner.replay(key, key + "-replay")
                with self.assertRaisesRegex(ValueError, "unknown remote run key"):
                    self.runner.status(key + "-replay")
                self.assertEqual(self.backend.calls, calls)

    def test_previously_prepared_replay_without_baseline_cannot_dispatch(self):
        packet = json.loads(self.packet)
        del packet["replay"]
        self.collect_attempt("legacy-original", canonical(packet))
        with patch("cti.remote_gpu.verify_replay_packet"):
            self.runner.replay("legacy-original", "legacy-pending")
        calls = self.backend.calls[:]
        with self.assertRaisesRegex(ValueError, "original baseline declaration"):
            self.runner.advance("legacy-pending", "submit")
        self.assertEqual(self.backend.calls, calls)
        self.assertEqual(self.runner.status("legacy-pending")["verdict"], "planned")

    def test_missing_or_corrupt_replay_objects_block_submit_without_contacting_gateway(self):
        plan = self.collect_attempt("verified", self.packet)
        self.runner.replay("verified", "pending")
        calls = self.backend.calls[:]
        for name in ("packet_sha256", "launcher_sha256"):
            ref = self.store.object_file(plan[name])
            raw = ref.read_bytes()
            for broken in ("missing", "corrupt"):
                with self.subTest(object=name, damage=broken):
                    if broken == "missing":
                        ref.unlink()
                    else:
                        ref.write_bytes(b"corrupt")
                    try:
                        with self.assertRaisesRegex(StoreError, "missing|digest mismatch"):
                            self.runner.advance("pending", "submit")
                        self.assertEqual(self.backend.calls, calls)
                    finally:
                        ref.write_bytes(raw)
        self.assertEqual(self.runner.status("pending")["verdict"], "planned")

    def test_baseline_must_be_a_distinct_captured_input(self):
        with self.assertRaisesRegex(ValueError, "baseline inputs must be distinct and included"):
            make_packet(self.source, ["run.sh"], "run.sh", [], [], "/opt/cuda/bin/nvcc",
                        baseline_inputs=["expected.out"])
        with self.assertRaisesRegex(ValueError, "baseline inputs must be distinct and included"):
            make_packet(self.source, ["run.sh"], "run.sh", [], [], "/opt/cuda/bin/nvcc",
                        baseline_inputs=["run.sh", "run.sh"])
        verify_replay_packet(make_packet(self.source, ["run.sh"], "run.sh", [], [], "/opt/cuda/bin/nvcc",
                                         baseline_inputs=["run.sh"]))

    def test_missing_reservation_after_contact_does_not_launch_again(self):
        self.runner.advance("one", "submit")
        self.runner.advance("one", "poll")
        self.backend.snapshot = None
        later = self.runner.advance("one", "submit")
        self.assertEqual(later["connection"], "unknown")
        self.assertEqual(later["reservation"]["slurm"]["job_id"], "41")
        self.assertEqual(self.backend.calls.count("submit"), 1)


if __name__ == "__main__":
    unittest.main()
