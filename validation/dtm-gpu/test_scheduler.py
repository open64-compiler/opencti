"""GPU admission and retained-plan invariants without a live worker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from cti.dtm_gpu import GpuScheduler, load, matches, pin


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.requirements = {"platform": "linux/amd64", "target": "sm_89", "memory_mib": 1024, "model": None}
        self.device = {"target": "sm_89", "memory_mib": 32760, "model": "NVIDIA RTX 5000 Ada Generation"}

    def test_hardware_requirements(self):
        self.assertTrue(matches(self.device, self.requirements))
        self.assertFalse(matches(self.device, {**self.requirements, "target": "sm_90"}))
        self.assertFalse(matches(self.device, {**self.requirements, "memory_mib": 40000}))
        self.assertFalse(matches(self.device, {**self.requirements, "model": "H20"}))

    def test_claim_survives_uncertain_connection(self):
        scheduler = GpuScheduler.__new__(GpuScheduler)
        scheduler.m = SimpleNamespace(jobs={
            "active": {"gpu": {"uuid": "a", "machine": "workstation"}, "run_key": "active", "state": "running"},
            "recover": {"gpu": {"uuid": "b", "machine": "workstation"}, "run_key": "recover", "state": "unknown"},
            "done": {"gpu": {"uuid": "c", "machine": "workstation"}, "run_key": "done", "state": "completed"},
            "queued": {"gpu": {"uuid": "d", "machine": "workstation"}, "run_key": "queued", "state": "queued"},
        })
        self.assertEqual(set(scheduler.claims()), {"a", "b", "d"})

    def test_plan_input_bound_by_digest(self):
        with TemporaryDirectory() as area:
            root = Path(area)
            source = root / "src"
            source.mkdir()
            entry = source / "run-cti-test.sh"
            entry.write_text("#!/bin/sh\n: > compare.results\n")
            entry.chmod(0o700)
            identifier = pin(root, source, "CUDA application", "sm_89", 1024, 30, [])
            plan, packet, _ = load(root, identifier)
            self.assertEqual(plan["requirements"]["device_type"], "gpu")
            self.assertEqual(plan["requirements"]["cpu_slots"], 1)
            entry.write_text("#!/bin/sh\nexit 1\n")
            self.assertNotEqual(identifier, pin(root, source, "CUDA application", "sm_89", 1024, 30, []))
            self.assertEqual(packet, load(root, identifier)[1])
            (root / "gpu-plans" / identifier / "packet.json").write_text(json.dumps({}))
            with self.assertRaises(ValueError):
                load(root, identifier)


if __name__ == "__main__":
    unittest.main()
