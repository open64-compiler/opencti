"""Exercise RV64 release checks with disposable archives and no compiler or network."""

import gzip
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import release_gate as gate
from cti.snapshots import Entry, pack
from cti.store import sha256


class RV64ReleaseTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.assets = Path(scratch.name)
        self.installer = self.assets / gate.SETUP
        self.installer.write_bytes((gate.ROOT / "tools/setup-opencti").read_bytes())
        self.tools = {
            "tools/open64-rvcc": Entry(0o755, (gate.ROOT / "tools/open64-rvcc").read_bytes()),
            "tools/open64-rvcc.Dockerfile": Entry(0o644, (gate.ROOT / "tools/open64-rvcc.Dockerfile").read_bytes()),
        }

    def candidate(self, tools):
        entries = {"opencti/" + name: entry for name, entry in tools.items()}
        entries["opencti/tools/setup-opencti"] = Entry(0o755, self.installer.read_bytes())
        entries[gate.INPUTS] = Entry(0o644, pack({"run.opt": Entry(0o644, b"")}))
        raw = gzip.compress(pack(entries))
        (self.assets / gate.ASSET).write_bytes(raw)
        (self.assets / (gate.ASSET + ".sha256")).write_text(f"{sha256(raw)}  {gate.ASSET}\n")
        gate.verify_assets(self.assets)
        return raw

    def test_bootstrap_targets_rc3_release_assets(self):
        installer = runpy.run_path(str(self.installer))
        self.assertEqual(installer["RELEASE_TAG"], "native-v0.1.0-rc.3")
        self.assertEqual(installer["RELEASE_URL"],
                         "https://github.com/open64-compiler/opencti/releases/download/native-v0.1.0-rc.3")
        self.assertEqual(installer["ASSET"], "opencti-native.tar.gz")

    def test_archive_rejects_missing_changed_or_wrong_mode_even_with_matching_sidecar(self):
        for name, entry in self.tools.items():
            for replacement in (None, entry._replace(data=b"changed"), entry._replace(mode=0o600)):
                with self.subTest(name=name, missing=replacement is None), self.assertRaisesRegex(ValueError, "RV64"):
                    tools = self.tools.copy()
                    if replacement is None:
                        del tools[name]
                    else:
                        tools[name] = replacement
                    self.candidate(tools)

    def test_installed_wrapper_reports_target_and_rechecks_both_files(self):
        raw = self.candidate(self.tools)
        runpy.run_path(str(self.installer))["extract_release"](raw, self.assets / "installation")
        root = self.assets / "installation/opencti"
        evidence = gate.verify_installed_rv64(root)
        self.assertEqual(evidence["dumpmachine"], "riscv64-unknown-linux-gnu")
        self.assertEqual(evidence["sha256"], {n: sha256(e.data) for n, e in self.tools.items()})
        with patch.object(gate.subprocess, "check_output", return_value="wrong-target\n"):
            with self.assertRaisesRegex(ValueError, "target"):
                gate.verify_installed_rv64(root)
        for name, entry in self.tools.items():
            path = root / name
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "permissions"):
                gate.verify_installed_rv64(root)
            path.chmod(entry.mode)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "contents"):
                gate.verify_installed_rv64(root)
            path.write_bytes(entry.data)


if __name__ == "__main__":
    unittest.main()
