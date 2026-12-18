"""Physical host grouping and GPU discovery must not grant scheduler capacity."""
from concurrent.futures import Future
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.dtm_hardware import HardwareInventory, gpu_rows

GPU = "GPU-0381ad70-db68-5358-de73-9721a6e11456, NVIDIA RTX 5000 Ada Generation, 8.9, 32760, 15, 0, 580.196.07"


class Hardware(unittest.TestCase):
    def test_gpu_identity_and_telemetry(self):
        device, = gpu_rows(GPU)
        self.assertEqual((device["target"], device["memory_mib"], device["utilization"]), ("sm_89", 32760, 0))
        with self.assertRaises(ValueError):
            gpu_rows(GPU + "\n" + GPU)
        with self.assertRaises(ValueError):
            gpu_rows(GPU.replace(", 15, 0,", ", 40000, 0,"))

    def test_group_same_engine_and_keep_probe_independent(self):
        config = {"ssh_hosts": {"a": {"ssh": "gpu-workstation", "engine": "engine"},
                                 "b": {"ssh": "gpu-workstation", "engine": "engine"}}}
        profile = {"profiles": {"a": 1, "b": 1}}
        hardware = HardwareInventory(config, profile["profiles"], False)
        try:
            readings = {key: {"engine": "engine", "at": int(time.time())} for key in ("a", "b")}
            sample = {"at": int(time.time()), "state": "detected", "devices": gpu_rows(GPU), "toolkit": "13.0.48"}
            with patch.object(hardware.executor, "submit") as submit:
                future = Future()
                submit.return_value = future
                row, = hardware.snapshot(profile, readings)
                self.assertEqual(row["profiles"], ["a", "b"])
                self.assertEqual(row["gpu"]["state"], "pending")
                future.set_result(sample)
                row, = hardware.snapshot(profile, readings)
                self.assertEqual(row["gpu"]["devices"], gpu_rows(GPU))
                self.assertEqual(submit.call_count, 1)
                row, = hardware.snapshot(profile, {})
                self.assertEqual(row["gpu"]["state"], "unavailable")
                self.assertEqual(row["gpu"]["devices"], gpu_rows(GPU))
                self.assertEqual(submit.call_count, 1)
        finally:
            hardware.close()

    def test_explicit_operator_mapping(self):
        profiles={"a":1,"b":1}
        with self.assertRaises(ValueError):
            HardwareInventory({"physical_hosts":{"one":{"profiles":["a"]}}}, profiles, True)
        with self.assertRaises(ValueError):
            HardwareInventory({"physical_hosts":{"one":{"profiles":["a","b"],"nvcc":"nvcc"}}}, profiles, True)
        config={"physical_hosts":{"workstation":{"profiles":["a","b"],"nvcc":"/opt/cuda/bin/nvcc"}}}
        hardware=HardwareInventory(config,profiles,False)
        try:
            row,=hardware.snapshot({"profiles":profiles},{})
            self.assertEqual((row["label"],row["nvcc"],row["gpu"]["state"]),("workstation","/opt/cuda/bin/nvcc","unavailable"))
        finally:
            hardware.close()


if __name__ == "__main__":
    unittest.main()
