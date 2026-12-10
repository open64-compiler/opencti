"""Regression checks for configuration precedence and bounds."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti.config import OPEN64_DSL, ResourcePolicy, load_config


class ResourceConfigTests(unittest.TestCase):
    def test_default_path_and_provider_precedence(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            with patch("cti.config.default_path", return_value=path):
                self.assertIsNone(load_config()[1].effective())
                path.write_text(json.dumps({"port": 0, "resources": {"local-docker": {
                    "platform": "linux/arm64",
                    "defaults": {"capture_mib": 24, "file_mib": 32},
                    "harnesses": {OPEN64_DSL: {"capture_mib": 256, "file_mib": 320, "timeout_seconds": 900}},
                }}}))
                port, policy = load_config()
        self.assertEqual(port, 0)
        ordinary, dsl = policy.effective(), policy.effective(OPEN64_DSL)
        self.assertEqual((ordinary["platform"], ordinary["capture_mib"]), ("linux/arm64", 24))
        self.assertEqual((dsl["capture_mib"], dsl["file_mib"], dsl["timeout_seconds"]), (256, 320, 900))
        self.assertEqual(policy.dsl_default_timeout(dsl), 30)
        self.assertEqual(policy.effective(platform="linux/amd64")["platform"], "linux/amd64")

    def test_rejects_invalid_site_policies(self):
        for value in (
            {"slurm": {}},
            {"local-docker": {"platform": "linux/unknown"}},
            {"local-docker": {"defaults": {"capture_mib": 257}}},
            {"local-docker": {"defaults": {"capture_mib": 100, "file_mib": 64}}},
            {"local-docker": {"harnesses": {OPEN64_DSL: {"phase_timeout_seconds": 150}}}},
            {"local-docker": {"defaults": {"cpus": True}}},
            {"local-docker": {"harnesses": {"unknown": {}}}},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ResourcePolicy(value)


if __name__ == "__main__":
    unittest.main()
