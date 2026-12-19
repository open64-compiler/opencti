"""Offline checks for exclusive host assignment and recovery of interrupted CPU units."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.api import APIError
from cti.dtm_campaign import campaign, interrupted_unit, schedule_retry
from cti.dtm_managed import Managed
from cti.dtm_pools import host_authority
from cti.dtm_worker import ASSIGNMENT
from cti.records import identity


class Authority(unittest.TestCase):
    def test_aliases_and_ssh_account(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "hosts"
            path.write_text("classic old\nmanaged GCC clang node. # two compilers\n")
            config = dict(host_authority_file=str(path), linux_hosts={"gcc": {"ssh": "test@Node"}})
            self.assertEqual(host_authority({}, ["x"]), {})
            self.assertEqual(host_authority(config, ["gcc", "clang"]), {"gcc": "gcc", "clang": "gcc"})
            for host in ("old", "unknown"):
                with self.assertRaises(APIError):
                    host_authority(config, [host])
            for bad in ("classic Node\nmanaged gcc", "managed node\nmanaged gcc", "managed gcc node NODE.",
                        "classic gcc\nmanaged GCC. node", "managed bad/name node gcc", "other gcc node"):
                path.write_text(bad)
                with self.assertRaises(APIError):
                    host_authority(config, ["gcc"])
            path.unlink()
            with self.assertRaises(APIError):
                host_authority(config, ["gcc"])


def lost_job():
    lost = dict(unit="a", plan_id="a-plan", run_key="case1", state="failed", worker_lost=True, retryable=True,
                identity="7:1:a", grant_generation=1, machine="a", endpoint={"owner": "owner", "engine": "worker",
                "container": "worker1", "image": "image"})
    done = dict(unit="b", plan_id="b-plan", state="completed", attempts=[dict(test="b/f", status="failed")])
    return dict(state="incomplete", owner="tester", run_key="test", plan="plan", pool="Default", ticket="group",
                generation="generation", tasks={"1": lost, "2": done}, retry_lost=True, priority=5)


class Retry(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.m = m = Managed.__new__(Managed)
        m.root = Path(tmp.name)
        m.journal = m.root / "jobs.json"
        self.job = lost_job()
        m.jobs = {"test": self.job}
        m.users = {"tester": "configured"}
        m.error = None
        m.reservations = Mock()
        m.direct = False

    def test_opt_in_and_attempt_bound(self):
        job = self.job
        schedule_retry(job)
        self.assertTrue(job["retry_pending"])
        for change in (dict(state="unknown"), dict(state="cancelled"), dict(state="completed"),
                       dict(retry_lost=False), dict(cancel_requested=True), dict(gpu_job=True),
                       dict(retry_error="review"), dict(attempt=3), dict(retry_key="another")):
            copy = dict(job, **change)
            schedule_retry(copy)
            self.assertNotIn("retry_pending", copy)
        with self.assertRaises(APIError):
            self.m.submit(dict(plan="plan", run_key="run", retry_lost=1), "tester")

    def test_no_mixed_incomplete_selection(self):
        for change in (dict(worker_lost=False), dict(retryable=False), dict(state="running"),
                       dict(state="queued"), dict(state="cancelled")):
            copy = deepcopy(self.job)
            copy["tasks"]["3"] = dict(copy["tasks"]["1"], unit="c", **change)
            schedule_retry(copy)
            self.assertNotIn("retry_pending", copy)

    def test_confirm_stop_before_cleanup(self):
        self.m.fleet = Mock()
        engine = self.m.fleet.hosts.engine.return_value
        engine.image = "image"
        engine.engine_id.return_value = "worker"
        with patch("cti.dtm_managed.interrupted_unit", return_value=True):
            engine.inspect.return_value.state = "running"
            self.assertFalse(self.m.confirmed_loss(self.job, "1"))
            engine.inspect.return_value = None
            self.assertTrue(self.m.confirmed_loss(self.job, "1"))
            engine.image = "other"
            self.assertFalse(self.m.confirmed_loss(self.job, "1"))
            engine.image = "image"
            engine.engine_id.return_value = "different"
            self.assertFalse(self.m.confirmed_loss(self.job, "1"))
            engine.engine_id.side_effect = OSError("disconnected")
            self.assertFalse(self.m.confirmed_loss(self.job, "1"))

    def test_conflicting_evidence(self):
        directory = self.m.root / "units" / "1"
        binding = dict(identity="7:1:a", engine="worker", program="code", container="c")
        task = self.job["tasks"]["1"]
        key = ["campaign", task["run_key"], "a/f", "original"]
        dispatch = dict(engine="worker", program_sha256="code", container_id="c")
        rows = [dict(kind="annotation", key=[ASSIGNMENT], data=dict(group="7", task="1", unit="a",
                     plan_id=task["plan_id"], run_key=task["run_key"])),
                dict(kind="attempt", key=key, data=dict(status="running", native_dispatch=dispatch))]
        output = directory / "state/native-work" / identity("attempt", key) / "output"
        output.mkdir(parents=True)
        (directory / "allocation.json").write_text(json.dumps(binding))
        with patch("cti.dtm_campaign.Store") as store:
            store.return_value.records.return_value = rows
            self.assertTrue(interrupted_unit(directory, binding, task))
            for path in [directory / f for f in ("returned.json", "transfer.json", "receipt.json", "ack.json")] + [
                    output / "result.json", output / "evidence.tar"]:
                path.touch()
                self.assertFalse(interrupted_unit(directory, binding, task))
                path.unlink()
            self.assertFalse(interrupted_unit(directory, dict(binding, engine="other"), task))
            dispatch["container_id"] = "different"
            self.assertFalse(interrupted_unit(directory, binding, task))
            dispatch["container_id"] = "c"
            rows.append(dict(kind="attempt", key=key, data=dict(status="passed")))
            self.assertFalse(interrupted_unit(directory, binding, task))

    def test_withdraw_pending_and_follow_child(self):
        schedule_retry(self.job)
        self.m.cancel(self.job)
        self.assertEqual(self.job["state"], "cancelled")
        self.assertNotIn("retry_pending", self.job)
        root = dict(lost_job(), retry_key="test")
        self.job = self.m.jobs["test"] = lost_job()
        schedule_retry(self.job)
        self.m.cancel(root)
        self.assertTrue(self.job["cancel_requested"])

    def test_queued_sibling_requires_both_permissions_and_original_evidence(self):
        m, job = self.m, self.job
        job.update(resume_unstarted=True, resume_pending=True, state="unknown")
        job["tasks"]["2"] = dict(state="queued", unit="b")
        for change in (dict(resume_unstarted=False), dict(retry_lost=False), dict(attempt=3),
                       dict(retry_error="conflict"), {}):
            copy = deepcopy(job)
            copy.update(change)
            queued = copy["tasks"]["2"]
            with patch("cti.dtm_managed.interrupted_unit", return_value=bool(change)), \
                    patch("cti.dtm_managed.restore_group") as restore:
                m.resume_queue(copy, [queued])
                restore.assert_not_called()
            self.assertEqual(queued["state"], "failed")
            self.assertEqual(copy["state"], "incomplete")
            self.assertNotIn("resume_pending", copy)

    def test_changed_permissions_and_evidence(self):
        self.m.submit = Mock()
        self.m.automatic_retry(self.job)
        self.assertIn("retry_error", self.job)
        self.assertNotIn("retry_pending", self.job)
        self.job.pop("retry_error")
        self.m.users.clear()
        with patch("cti.dtm_managed.interrupted_unit", return_value=True):
            self.m.automatic_retry(self.job)
        self.assertIn("retry_error", self.job)
        self.m.submit.assert_not_called()

    def test_aggregate_latest_per_unit(self):
        jobs = self.m.jobs
        root = self.job
        schedule_retry(root)
        self.assertEqual(campaign(jobs, root)["state"], "retrying")
        root.pop("retry_pending")
        root["retry_key"] = "two"
        second = jobs["two"] = dict(lost_job(), run_key="two", retry_of="test", attempt=2)
        second["tasks"].pop("2")
        self.assertIsNone(campaign(jobs, root)["totals"])
        second["retry_key"] = "three"
        third = jobs["three"] = dict(deepcopy(second), run_key="three", retry_of="two", attempt=3, state="completed")
        third.pop("retry_key")
        third["tasks"]["1"].update(state="completed", attempts=[dict(test="a/f", status="passed")])
        result = campaign(jobs, root)
        self.assertEqual(result["jobs"], ["test", "two", "three"])
        self.assertEqual(result["totals"], [2, 1, 1])
        self.assertEqual(result["units"]["b"]["job"], "test")
        self.assertNotIn("job", root["tasks"]["2"])
        with self.assertRaises(APIError):
            campaign(jobs, second)
        for change in (dict(plan="other"), dict(owner="different"), dict(retry_of="test"), dict(retry_key="two")):
            with self.assertRaises(APIError):
                campaign(dict(jobs, three=dict(third, **change)), root)
        third["tasks"]["1"]["plan_id"] = "wrong"
        with self.assertRaises(APIError):
            campaign(jobs, root)


if __name__ == "__main__":
    unittest.main()
