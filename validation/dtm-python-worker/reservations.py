"""Deterministic managed lease and notification tests. No external services."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.api import APIError
from cti.dtm_mail import deliver
from cti.dtm_reservations import Reservations


class Leases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        profiles = ["one", "alias", "two"]
        self.m = m = Mock(root=self.root, direct=True, users={"user"}, jobs={})
        m.config = {"performance_hosts": profiles, "linux_hosts": {k: {"host_id": k} for k in profiles},
                    "reservation_mail": {"user": "user@example.invalid"}}
        m.hardware.members = {"one": "left", "alias": "left", "two": "right"}
        m.fleet.hosts.samples = {}
        m.fleet.hosts.blocked.return_value = False
        m.fleet.faults = set()
        m.inventory.healthy_until = time.time() + 60
        self.policy = dict(priority=2, max_priority=8, pools=["Default"])
        m.inventory.state = dict(profiles=profiles, machines=dict.fromkeys(profiles, "enabled"),
                                 grants={h: dict(slots=2, expires=0) for h in profiles},
                                 policies={"user": self.policy}, pools={"Default": profiles})
        m.gpu.claims.return_value = {}
        m.command.return_value = "HELD%"
        self.leases = Reservations(m)

    def reserve(self, operation, **options):
        body = dict(operation=operation, machine="one", reason="measure", wait_seconds=30, duration_seconds=60)
        return self.leases.change("reservations", {**body, **options}, "user", False)

    def test_candidate_switch_and_policy_reduction(self):
        self.reserve("busy")
        self.reserve("also-busy", machine="two")
        request = dict(priority=7, alternatives=["two"])
        second = self.reserve("second", **request)
        self.assertEqual(second["state"], "waiting")
        self.policy["max_priority"] = 3
        self.leases.change("reservations/also-busy/release", {}, "user", False)
        self.assertEqual((second["state"], second["machine"], second["priority"]), ("active", "two", 3))
        self.leases = Reservations(self.m)
        self.assertEqual(self.reserve("second", **request), second)
        self.assertEqual(self.leases.held, {"one", "alias", "two"})
        with self.assertRaises(APIError):
            self.reserve("second", priority=3)
        with self.assertRaises(APIError):
            self.reserve("bad", alternatives=["one"])

    def test_upgrade_fences_all_aliases_and_cancellation(self):
        ref = dict(run_key="test", ticket="a"*32, identity="1:1:group/unit")
        task = dict(machine="one", state="running", identity=ref["identity"], endpoint={"process": "fixture"})
        job = self.m.jobs["test"] = dict(owner="user", ticket=ref["ticket"], priority=7,
                                         state="running", tasks={"1": task})
        self.m.command.return_value = "HELD%one,alias"
        row = self.reserve("upgrade", task=ref)
        self.assertEqual(row["state"], "waiting")
        with self.assertRaises(APIError):
            self.reserve("duplicate", task=ref)
        self.m.command.side_effect = lambda cmd, *_: "SOLE" if cmd == "SOLE" else "HELD%one"
        self.leases.tick(force=True)
        self.assertEqual(row["state"], "active")
        job["state"] = "unknown"
        self.leases = Reservations(self.m)
        self.assertEqual(self.leases.held, {"one", "alias"})
        job["state"] = "cancelling"
        self.leases.tick(force=True)
        self.assertFalse(self.leases.held)
        self.assertEqual(self.leases.rows[-1]["state"], "released")
        job["state"] = "running"
        task["pending_finish"] = 0
        with self.assertRaises(APIError):
            self.reserve("too-late", task=ref)

    def test_mail_recovery_and_local_capture(self):
        with patch("cti.dtm_reservations.publish", side_effect=OSError("fixture failure")):
            row = self.reserve("mail")
            self.assertEqual(row["mail_pending"], ["active"])
        self.leases = Reservations(self.m)
        self.leases.change("reservations/mail/release", {}, "user", False)
        # Only use this temporary sink. Never hand messages to an actual MTA.
        sink = self.root / "fake-sendmail"
        sink.write_text("#!/bin/sh\nexit 1\n")
        sink.chmod(0o700)
        with self.assertRaises(subprocess.CalledProcessError):
            deliver(self.root, sink)
        sink.write_text('#!/bin/sh\ntest "$1" = -i && test "$2" = -t && cat >> "$0.log"\n')
        self.assertEqual(deliver(self.root, sink), 2)
        self.assertEqual(deliver(self.root, sink), 0)
        text = sink.with_suffix(".log").read_text()
        self.assertEqual(text.count("To: user@example.invalid"), 2)
        self.assertIn("<mail-active@dtm.localhost>", text)
        self.assertIn("<mail-released@dtm.localhost>", text)
        self.m.config["reservation_mail"]["user"] += "\nBcc: bad@example.invalid"
        with self.assertRaises(APIError):
            Reservations(self.m)


if __name__ == "__main__":
    unittest.main()
