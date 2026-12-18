"""Cross-compilation recipe pinning, generated output retention, and cancellation."""
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cti import dtm_frontend
from cti.dtm_gpu import load, pin_pipeline
from cti.store import sha256


class Pipeline(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        unit = self.root / "unit"
        (unit / "Src").mkdir(parents=True)
        (unit / "compiler").mkdir()
        (unit / "Src/pilot.py").write_text("print('source')\n")
        (unit / "Src/selected.cu").write_text("old CUDA\n")
        launcher = unit / "Src/run-cti-test.sh"
        launcher.write_text("#!/bin/sh\n: > compare.results\n")
        launcher.chmod(0o700)
        (unit / "compiler/compile.sh").write_text("#!/bin/sh\n")
        (unit / "compiler/bind-launch.py").write_text("# binding\n")
        self.source = {"unit": str(unit), "test": "CUDA fixture", "target": "sm_89", "device": "ada",
                       "memory_mib": 1024, "timeout_seconds": 90, "frontend_timeout_seconds": 30,
                       "frontend_inputs": ["pilot.py"], "generated_cuda": "selected.cu",
                       "artifacts": ["actual.out"], "profile_entry": "gemm",
                       "evidence": ["selected.cu", "openpy.log", "whirl2c.log", "openpy.phase.t"]}
        self.frontend = {"image": "sha256:" + "a" * 64, "revision": "b" * 40}
        identifier = pin_pipeline(self.root, self.source, self.frontend, "nsys")
        self.plan, self.packet, _ = load(self.root, identifier)
        self.attempt = self.root / "attempt"
        self.attempt.mkdir()

    def test_pin_frontend_and_profiler(self):
        spec = self.plan["frontend"]
        self.assertEqual(spec["image"], self.frontend["image"])
        self.assertEqual(spec["profiler"], "nsys")
        self.assertEqual(spec["artifacts"], ["actual.out", "profile.nsys-rep", "profile.csv"])
        self.assertEqual(self.plan["packet_sha256"], sha256(self.packet))

    def test_retained_fresh_cuda_is_used_and_not_generated_twice(self):
        def execute(command, **kwargs):
            # Simulate the approved image's compile and bind stages.
            volumes = [command[i+1].split(":")[0] for i, arg in enumerate(command) if arg == "-v"]
            stage, unit = map(Path, volumes[:2])
            for filename in self.source["evidence"]:
                (stage / filename).write_text("fresh CUDA\n" if filename == "selected.cu" else "compiler evidence\n")
            (unit / "selected.cu").write_bytes((stage / "selected.cu").read_bytes())
            return SimpleNamespace(poll=lambda: 0, returncode=0)
        details = [{"Id": self.frontend["image"], "Architecture": "amd64",
                    "Config": {"Labels": {"org.opencontainers.image.revision": self.frontend["revision"]}}}]
        with patch.object(dtm_frontend, "stop_container"), patch.object(dtm_frontend, "docker",
                return_value=SimpleNamespace(returncode=0, stdout=json.dumps(details).encode())), \
                patch.object(dtm_frontend.subprocess, "Popen", side_effect=execute) as launch:
            receipt = dtm_frontend.build(self.attempt, self.plan, self.packet)
            self.assertEqual(receipt["state"], "completed")
            self.assertEqual(receipt["cuda_sha256"], sha256(b"fresh CUDA\n"))
            packet = json.loads((self.attempt / "prepared-packet.json").read_bytes())
            self.assertEqual(base64.b64decode(packet["files"]["selected.cu"]["data"]), b"fresh CUDA\n")
            self.assertEqual(dtm_frontend.build(self.attempt, self.plan, self.packet), receipt)
            launch.assert_called_once()
        (self.attempt / "prepared-packet.json").write_text("{}")
        with self.assertRaises(ValueError):
            dtm_frontend.retained(self.attempt, receipt)

    def test_missing_image_is_a_local_failure_with_no_gpu_packet(self):
        with patch.object(dtm_frontend, "docker",
                          return_value=SimpleNamespace(returncode=1, stdout=b"")):
            receipt = dtm_frontend.build(self.attempt, self.plan, self.packet)
        self.assertEqual(receipt["state"], "failed")
        self.assertFalse((self.attempt / "prepared-packet.json").exists())

    def test_cancelled_frontend_never_prepares_a_gpu_packet(self):
        (self.attempt / "frontend.cancel").touch()
        with patch.object(dtm_frontend, "stop_container"), patch.object(dtm_frontend.subprocess, "Popen") as launch:
            receipt = dtm_frontend.build(self.attempt, self.plan, self.packet)
            launch.assert_not_called()
        self.assertEqual(receipt["state"], "cancelled")
        self.assertNotIn("packet_sha256", receipt)
        self.assertFalse((self.attempt / "prepared-packet.json").exists())


if __name__ == "__main__":
    unittest.main()
