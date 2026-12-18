"""Pinned native compiler selection and shared physical capacity contracts."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti.adapters.regression_suite import registration
from cti.dtm_linux import LinuxHost, LinuxHosts
from cti.dtm_pools import worker_limits
from cti.dtm_process import compiler_tree
from cti.snapshots import Entry
from cti.worker_profiles import LinuxProfile, LIMITS, worker_for


class CompilerProfiles(unittest.TestCase):
    def setUp(self):
        self.gcc = LinuxProfile("a" * 64, "linux/amd64", LIMITS)
        self.open64 = LinuxProfile("b" * 64, "linux/amd64", LIMITS, compiler="/home/test/open64/bin/opencc")
        self.spec = {"host_id": "c" * 64}

    def test_exact_compiler_and_fingerprint(self):
        host = LinuxHost(self.gcc, {**self.spec, "compiler": {
            "path": self.open64.compiler, "root": "/home/test/open64", "toolchain": self.open64.toolchain}})
        self.assertTrue(host.matches(self.open64))
        self.assertFalse(host.matches(self.gcc))
        self.assertFalse(host.matches(LinuxProfile(self.gcc.toolchain, self.open64.platform, LIMITS,
                                                   compiler=self.open64.compiler)))
        self.assertFalse(host.matches(LinuxProfile(self.open64.toolchain, self.open64.platform, LIMITS)))
        self.assertTrue(LinuxHost(self.gcc, self.spec).matches(self.gcc))
        with self.assertRaises(ValueError):
            LinuxHost(self.gcc, {**self.spec, "compiler": {
                "path": "/usr/bin/gcc", "root": "/home/test/open64", "toolchain": "b" * 64}})

    def test_native_plan_compiler_path(self):
        value = {"schema": "opencti.regression-suite/v1", "unit": "Regression/lno",
                 "worker": {"platform": "linux/amd64", "compiler": self.open64.compiler},
                 "cases": {"bug15841.c": {"allow_overrides": False}}}
        entries = {"regression-suite.json": Entry(0o644, json.dumps(value).encode())}
        self.assertEqual(registration(entries, direct_linux=True), value)
        with self.assertRaises(ValueError):
            registration(entries)
        profile = worker_for({"image_id": None, "linux_toolchain": self.open64.toolchain,
                              "regression_worker": value["worker"]})
        self.assertEqual(profile.compiler, self.open64.compiler)
        self.assertEqual(profile.toolchain, self.open64.toolchain)

    def test_installation_digest_includes_compiler_phases(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            driver = root / "opencc"
            driver.write_bytes(b"driver")
            backend = root / "be"
            backend.write_bytes(b"old backend")
            (root / "driver-alias").symlink_to(driver.name)
            original = compiler_tree(root)
            backend.write_bytes(b"new backend")
            self.assertNotEqual(original, compiler_tree(root))
            backend.write_bytes(b"old backend")
            self.assertEqual(original, compiler_tree(root))

    def test_unavailable_profile_still_reserves_physical_capacity(self):
        hosts = LinuxHosts({"linux/amd64": self.gcc}, {"linux_hosts": {"gcc": self.spec, "open64": {
            **self.spec, "compiler": {"path": self.open64.compiler, "root": "/home/test/open64",
                                      "toolchain": self.open64.toolchain}}}})
        state = {"profiles": {"gcc": 1, "open64": 1}, "architectures": {"gcc": "x86_64", "open64": "x86_64"},
                 "machines": {"gcc": "enabled", "open64": "enabled"},
                 "grants": {"gcc": {"slots": 5, "expires": 0}, "open64": {"slots": 4, "expires": 0}}}
        import time
        def probe(_):
            hosts.samples = {"gcc": {"engine": self.spec["host_id"], "at": time.time(), "cores": 44}}
        with patch("cti.dtm_hosts.Hosts.probe", side_effect=probe):
            hosts.probe(state)
        self.assertEqual(worker_limits(state, hosts.samples, 80), {"gcc": 31, "open64": 0})


if __name__ == "__main__":
    unittest.main()
