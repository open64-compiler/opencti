"""Failures at the reservation and artifact-transfer boundaries."""
import json
from pathlib import Path
import tempfile
import unittest

from cti.catalog import Catalog
from cti.remote_gpu import RemoteGpu, TransportError, make_packet
from cti.store import Store, canonical, sha256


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
        self.packet = make_packet(src, ["run.sh"], "run.sh", [], [], "/opt/cuda/bin/nvcc")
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
