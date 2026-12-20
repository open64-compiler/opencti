"""Offline shared-host coordination, restart and drain checks."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.api import APIError
from cti.dtm_claims import HostClaims
from cti.dtm_pools import host_authority


class Claims(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.spool = root / "pool"
        self.spool.mkdir(mode=0o700)
        path = root / "hosts"
        path.write_text("shared Node. gcc clang node.example\nmanaged other\n")
        self.directory = root / "hosts.claims"
        self.directory.mkdir(mode=0o700)
        self.marker = self.directory / "node"
        self.config = dict(host_authority_file=str(path))
        self.shared = {}
        profiles = {"gcc": 2, "clang": 2}
        host_authority(self.config, profiles, shared=self.shared)
        self.claims = self.restart()
        self.state = dict(profiles=profiles, machines=dict.fromkeys(profiles, "enabled"),
                          grants={"gcc": dict(expires=0, slots=1)})
        self.m = m = Mock(jobs={})
        m.inventory.state = self.state
        m.inventory.unavailable = set()
        m.fleet.active = {}
        m.fleet.idle = {h: [] for h in profiles}
        m.gpu.claims.return_value = {}
        m.reservations.rows = []
        m.command.return_value = "DRAINED"

    def restart(self):
        return HostClaims(self.spool, self.shared, self.config, False)

    def drain(self):
        self.claims.prepare(self.state, {})
        self.state["machines"]["gcc"] = "draining"
        self.assertEqual(self.claims.prepare(self.state, {}), {"gcc", "clang"})

    def tick(self):
        self.claims.next_check = 0
        self.claims.tick(self.m)

    def test_authority_must_identify_every_alias(self):
        self.assertEqual(self.shared, {"gcc": "node", "clang": "node"})
        cfg = dict(self.config, ssh_hosts={"gcc": {"ssh": "user@other"}})
        with self.assertRaises(APIError):
            host_authority(cfg, ["gcc"], shared={})
        with self.assertRaises(APIError):
            self.claims.verify_aliases(["gcc", "other"], {})
        with self.assertRaises(APIError):
            host_authority(self.config, ["clang"])

    def test_private_directory_required(self):
        self.directory.chmod(0o755)
        with self.assertRaises(APIError):
            self.restart()

    def test_restart_and_copied_spool(self):
        self.assertFalse(self.claims.prepare(self.state, {}))
        self.assertFalse(self.restart().prepare(self.state, {}))
        other = self.spool.parent / "copy"
        other.mkdir()
        (other / "host-owner.json").write_bytes((self.spool / "host-owner.json").read_bytes())
        foreign = HostClaims(other, self.shared, self.config, False)
        self.assertEqual(foreign.prepare(self.state, {}), {"gcc", "clang"})
        self.assertEqual(foreign.snapshot()["gcc"], "Other or unverified")

    def test_empty_and_foreign_claims_are_never_stolen(self):
        for marker in (b"", b"classic example", b"performance example", b"unknown"):
            self.marker.write_bytes(marker)
            self.assertEqual(self.claims.prepare(self.state, {}), {"gcc", "clang"})
            self.assertEqual(self.marker.read_bytes(), marker)
        self.marker.unlink()
        self.tick()
        self.m.inventory.apply.assert_called_once()

    def test_changed_marker_blocks_release(self):
        self.drain()
        self.marker.write_bytes(b"classic foreign")
        with self.assertRaises(APIError):
            self.tick()
        self.assertEqual(self.marker.read_bytes(), b"classic foreign")

    def test_last_alias_and_expiry(self):
        self.state["grants"]["clang"] = dict(slots=1, expires=0)
        self.claims.prepare(self.state, {})
        self.state["machines"]["gcc"] = "disabled"
        self.tick()
        self.assertTrue(self.marker.exists())
        self.state["grants"]["clang"]["expires"] = time.time() - 1
        self.m.inventory.apply.side_effect = lambda: self.claims.prepare(self.state, {})
        self.tick()
        self.assertFalse(self.marker.exists())
        self.m.command.assert_called_once_with("DRAINED", "clang", "gcc")

    def test_controller_and_java_must_both_confirm(self):
        self.drain()
        self.m.jobs = {"job": {"state": "unknown", "tasks": {}}}
        self.tick()
        self.m.jobs = {"job": {"state": "running", "tasks": {"1": {
            "state": "running", "machine": "clang", "pause": {"state": "paused"}}}}}
        self.tick()
        self.m.jobs = {}
        self.m.gpu.claims.return_value = {"uuid": {"machine": "gcc"}}
        self.tick()
        self.m.gpu.claims.return_value = {}
        self.m.reservations.rows = [{"state": "active", "profiles": ["clang"]}]
        self.tick()
        self.m.reservations.rows.clear()
        self.m.command.assert_not_called()
        self.m.command.return_value = "BUSY"
        self.tick()
        self.assertTrue(self.marker.exists())
        self.m.command.return_value = "DRAINED"
        self.m.fleet.idle["gcc"].append("worker")
        self.tick()
        self.assertTrue(self.marker.exists())
        self.m.fleet.idle["gcc"].clear()
        self.tick()
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
