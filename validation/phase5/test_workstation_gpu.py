"""Contract tests for the one-board OpenCTI workstation backend."""
import json
import tempfile
import unittest
from pathlib import Path

from cti import workstation_gpu
from cti.backends import h20_worker as worker


class WorkstationTest(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name)
        self.board = {"uuid": "GPU-01234567-89ab-cdef-1234-0123456789ab",
                      "target": "cuda/sm_89", "model": "NVIDIA RTX 5000 Ada Generation"}
        self.profile = {"gpu": self.board, "scheduler": "flock", "host": "gpu-workstation",
                        "staging": "/home/test/jobs", "nvcc": "/usr/local/cuda/bin/nvcc"}

    def test_pin_and_reject_duplicate_results(self):
        unit = self.root / "unit"
        (unit / "Src").mkdir(parents=True)
        (unit / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
        entry = unit / "Src" / "run-cti-test.sh"
        entry.write_text("#!/bin/sh\n: > compare.results\n")
        entry.chmod(0o700)
        attempt = self.root / "attempt"
        workstation_gpu.pin(unit, self.profile, attempt, [])
        packet = (attempt / "packet.json").read_bytes()
        plan = json.loads((attempt / "plan.json").read_text())
        self.assertEqual(worker.digest(packet), plan["packet_sha256"])
        settings = json.loads(packet)["settings"]
        self.assertEqual(settings["workstation"], self.board)
        self.assertEqual(settings["gpu_count"], 1)
        self.assertEqual(settings["target"], "cuda/sm_89")
        self.assertEqual(worker.PROFILE["gpu_count"], 8)
        with self.assertRaises(FileExistsError):
            workstation_gpu.pin(unit, self.profile, attempt, [])

    def test_invalid_uuid_or_scheduler(self):
        with self.assertRaises(ValueError):
            worker.check_workstation({**self.board, "uuid": "GPU-0"})
        path = self.root / "profile.json"
        path.write_text(json.dumps({**self.profile, "scheduler": "unknown"}))
        with self.assertRaises(ValueError):
            workstation_gpu.load_profile(path)
