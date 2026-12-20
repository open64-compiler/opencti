"""Offline tests for the CPU collector handshake and managed slot accounting."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.api import APIError
from cti.dtm_pause import advance, boundary, control, finish, parked
from cti.dtm_pools import save


class PauseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.directory = root / "ticket/units/1"
        self.directory.mkdir(parents=True)
        (root / "ticket/TMmsgs").mkdir()
        self.task = dict(state="running", identity="7:1:unit", machine="a", endpoint={"container": "first"},
                         case_count=3, grant_generation=3)
        self.job = dict(state="running", owner="tester", ticket="ticket", generation="original",
                        pool="Default", tasks={"1": self.task})
        self.m = Mock(root=root, jobs={"test": self.job}, journal=root / "jobs.json", executions={("ticket","1")})
        self.m.inventory.state = {"policies": {"tester": {"pools": []}}}
        self.body = dict(ticket="ticket", identity=self.task["identity"], sequence=1)

    def request(self, action="pause", **changes):
        return control(self.m, self.job, {**self.body, **changes}, action, "tester")

    def acknowledge(self):
        pause = self.request()
        save(self.directory / "pause-1.ready", dict(binding=pause["binding"], sequence=1,
                                                     expires=1000, completed=1))
        self.m.command.return_value = "PAUSED"
        advance(self.m, self.job, "1")
        self.assertTrue(parked(self.task))
        return pause

    def test_boundary_required_and_withdrawal(self):
        pause = self.request()
        advance(self.m, self.job, "1")
        self.assertFalse(parked(self.task))
        self.assertEqual(self.request("resume")["state"], "withdrawn")
        self.assertEqual(boundary(self.directory, pause["binding"], 1, 20, lambda: False), 20)
        self.m.command.assert_not_called()
        self.assertEqual(self.request()["state"], "withdrawn")
        self.assertEqual(self.request(sequence=2)["state"], "requested")
        with self.assertRaises(APIError):
            self.request("resume", sequence=1)

    def test_expiry_never_sends_resume(self):
        pause = self.request()
        with patch("cti.dtm_pause.time.monotonic", side_effect=[10, 21]):
            self.assertEqual(boundary(self.directory, pause["binding"], 1, 10, lambda: False), 0)
        finish(self.directory, self.task, False)
        self.assertEqual(pause["state"], "expired")
        self.assertFalse((self.directory / "pause-1.go").exists())

    def test_expiry_cancels_every_unsent_case(self):
        from cti.dtm_transfer import UnitTransfer
        transfer = UnitTransfer.__new__(UnitTransfer)
        transfer.directory = self.directory
        transfer.transfers = [{"attempt": "first"}]
        transfer.pause_budget = 10
        transfer.binding = self.request()["binding"]
        transfer.offline = 0
        transfer.store = Mock()
        transfer.install = Mock()
        transfer.send = Mock()
        transfer.cancelled = lambda: False
        keys = [["campaign", "run", case, "original"] for case in ("second", "last")]
        transfer.store.records.return_value = [dict(kind="attempt", key=k, data=dict(status="planned")) for k in keys]
        with patch("cti.dtm_pause.time.monotonic", side_effect=[10, 21]):
            for key in keys:
                transfer.attempt(key, {}, "script")
        transfer.send.assert_not_called()
        self.assertEqual(transfer.install.call_count, 2)
        for call in transfer.install.call_args_list:
            self.assertEqual(call.args[1]["tag"], "Cancelled")

    def test_cancel_while_waiting(self):
        pause = self.request()
        self.assertEqual(boundary(self.directory, pause["binding"], 1, 10, lambda: True), 10)
        self.job["cancel_requested"] = True
        advance(self.m, self.job, "1")
        self.m.command.assert_not_called()
        finish(self.directory, self.task, True)
        self.assertEqual(pause["state"], "cancelled")

    def test_cancel_parked_assignment_does_not_contact_idle_worker(self):
        from cti.dtm_managed import Managed
        self.acknowledge()
        self.m.fleet.active = {("ticket", "1"): Mock()}
        Managed.cancel(self.m, self.job)
        self.assertTrue((self.m.root / "ticket/TMmsgs/dtm_cancel.1").exists())
        self.m.command.assert_called_with("KILL", "ticket")
        self.m.fleet.active["ticket", "1"].cancel.assert_not_called()

    def test_reject_wrong_assignment_and_stale_sequence(self):
        for fields in (dict(ticket="other"), dict(identity="7:2:unit"), dict(sequence=True), dict(sequence=2)):
            with self.assertRaises(APIError):
                self.request(**fields)
        with self.assertRaises(APIError):
            self.request("resume")
        self.assertFalse((self.directory / "pause.json").exists())

    def test_unsupported_modes(self):
        for target, fields in ((self.job, dict(gpu_job=True)), (self.job, dict(cancel_requested=True)),
                               (self.task, dict(case_count=1)), (self.task, dict(pending_finish=0)),
                               (self.task["endpoint"], dict(offline_seconds=60))):
            with patch.dict(target, fields), self.assertRaises(APIError):
                self.request()

    def test_invalid_ack_keeps_slot(self):
        self.request()
        save(self.directory / "pause-1.ready", dict(binding="other", sequence=1, expires=100, completed=1))
        advance(self.m, self.job, "1")
        self.assertTrue((self.m.root / "ticket/TMmsgs/dtm_cancel.1").exists())
        self.assertFalse(parked(self.task))
        self.m.command.assert_not_called()

    def test_wrong_collector_and_resume_token(self):
        pause = self.request()
        with self.assertRaises(APIError):
            boundary(self.directory, "another", 1, 10, lambda: False)
        save(self.directory / "pause-1.go", dict(binding=pause["binding"], sequence=2))
        with self.assertRaises(APIError):
            boundary(self.directory, pause["binding"], 1, 10, lambda: False)

    def test_readmission_waits_for_policy_and_slot(self):
        pause = self.acknowledge()
        self.request("resume")
        self.assertTrue(parked(self.task))
        policy = self.m.inventory.state["policies"]["tester"]
        policy["pools"] = ["Other"]
        self.m.command.reset_mock()
        advance(self.m, self.job, "1")
        self.m.command.assert_not_called()
        policy["pools"] = ["Default"]
        self.m.command.return_value = "BUSY"
        advance(self.m, self.job, "1")
        self.assertTrue(parked(self.task))
        self.assertFalse((self.directory / "pause-1.go").exists())
        self.m.command.return_value = "ACTIVE"
        advance(self.m, self.job, "1")
        self.assertFalse(parked(self.task))
        self.assertEqual(json.loads((self.directory / "pause-1.go").read_bytes()),
                         dict(binding=pause["binding"], sequence=1))
        self.assertEqual(self.request("resume")["state"], "resumed")

    def test_only_one_pause_per_profile(self):
        self.m.jobs["another"] = dict(tasks={"2": dict(state="running", machine="a", pause={"state":"resuming"})})
        with self.assertRaises(APIError):
            self.request()


if __name__ == "__main__":
    unittest.main()
