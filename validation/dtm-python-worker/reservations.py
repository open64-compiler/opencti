"""Deterministic managed lease and notification tests. No external services."""
from io import StringIO
import os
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
        m.inventory.unavailable = set()
        m.inventory.healthy_until = time.time() + 60
        self.policy = dict(priority=2, max_priority=8, pools=["Default"])
        m.inventory.state = dict(architectures=dict.fromkeys(profiles, "x86_64"),
                                 profiles=profiles, machines=dict.fromkeys(profiles, "enabled"),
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
        job = self.m.jobs["test"] = dict(owner="user", arch="x86_64", ticket=ref["ticket"], priority=7,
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

    def running(self, key, host, gpu=None):
        ref = dict(run_key=key, ticket=key * 32, identity=f"1:1:{key}")
        task = dict(machine=host, state="running", identity=ref["identity"])
        job = self.m.jobs[key] = dict(owner="user", run_key=key, arch="x86_64", ticket=ref["ticket"],
                                      priority=4, state="running", tasks={"1": task})
        if gpu:
            job.update(gpu_job=True, gpu={"machine": host, "uuid": gpu})
            task["gpu_uuid"] = gpu
        else:
            task["endpoint"] = {"process": key}
        return ref

    def returned(self, key):
        job = self.m.jobs[key]
        job["state"] = "completed"
        task = job["tasks"]["1"]
        task.pop("pending_finish", None)
        task.update(state="completed", dispatch=0, worker_released=True, run_id="id", transfer_sha256="digest")
        return task

    def test_inactive_waiter_drains_target_and_preserves_deadline(self):
        ref = self.running("a", "one")
        self.running("b", "two")
        row = self.reserve("wait", task=ref, machine="two", keep_after_return=True)
        deadline = row["deadline"]
        self.returned("a")
        self.leases.tick(force=True)
        self.assertIn("inactive_since", row)
        self.assertEqual(row["state"], "waiting")
        self.assertEqual(self.leases.held, {"two"})
        self.assertEqual(row["deadline"], deadline)
        self.returned("b")
        self.m.command.return_value = "HELD%two"
        self.leases.tick(force=True)
        self.assertEqual(row["state"], "waiting")
        self.m.command.return_value = "HELD%"
        self.leases.tick(force=True)
        self.assertEqual(row["state"], "active")
        self.assertEqual(self.leases.blocked, {"two"})
        self.assertEqual(self.m.jobs["a"]["state"], "completed")
        self.leases.cancel_retained(self.m.jobs["a"])
        self.assertEqual(row["state"], "released")
        self.assertFalse(self.leases.held)

    def test_inactive_upgrade_restarts_and_expires(self):
        ref = self.running("a", "one")
        self.m.command.side_effect = lambda cmd, *_: "SOLE" if cmd == "SOLE" else "HELD%one"
        row = self.reserve("keep", task=ref, keep_after_return=True)
        task = self.m.jobs["a"]["tasks"]["1"]
        task.update(worker_released=True, pending_finish=0)
        self.leases.tick(force=True)
        self.assertNotIn("inactive_since", row)
        self.assertEqual(row["state"], "active")
        self.returned("a")
        self.leases = Reservations(self.m)
        self.assertEqual(self.leases.held, {"one", "alias"})
        restored, = self.leases.rows
        self.assertIn("inactive_since", restored)
        self.assertEqual(restored["expires"], row["expires"])
        with patch("cti.dtm_reservations.time.time", return_value=row["expires"] + 1):
            self.leases.tick(force=True)
        self.assertEqual(restored["state"], "expired")
        self.assertFalse(self.leases.held)

    def test_no_retention_for_unconfirmed_or_cancelled_return(self):
        for number, change in enumerate((dict(worker_released=False), dict(dispatch=5), dict(transfer_sha256=None),
                                         dict(state="failed"), dict(run_id=None), dict(machine="two"))):
            key = str(number)
            ref = self.running(key, "one")
            row = self.reserve("keep" + key, task=ref, machine="two", keep_after_return=True)
            self.returned(key).update(change)
            self.leases.tick(force=True)
            self.assertNotIn("inactive_since", row)
            self.assertEqual(row["state"], "cancelled")

    def test_retention_requires_a_live_cpu_reference(self):
        ref = self.running("a", "one")
        gpu = self.running("g", "two", "GPU-1")
        self.m.gpu.claims.return_value = {"GPU-1": dict(run_key="g", machine="two", state="running")}
        for fields in (dict(keep_after_return=True), dict(keep_after_return=1, task=ref),
                       dict(keep_after_return=True, task=gpu)):
            with self.assertRaises(APIError):
                self.reserve("bad", **fields)
        self.returned("a")
        with self.assertRaises(APIError):
            self.reserve("late", task=ref, keep_after_return=True)

    def test_cross_host_queue_and_cycle(self):
        left = self.running("a", "one")
        right = self.running("b", "two")
        request = self.reserve("forward", task=left, machine="two")
        self.assertEqual(request["state"], "waiting")
        self.assertEqual(self.leases.held, {"two"})
        with self.assertRaisesRegex(APIError, "Circular wait"):
            self.reserve("reverse", task=right, machine="alias")
        with self.assertRaisesRegex(APIError, "already has"):
            self.reserve("second", task=left)
        self.m.jobs["b"]["tasks"]["1"]["state"] = "completed"
        self.m.command.side_effect = lambda cmd, *_: "BUSY" if cmd == "BORROW" else "HELD%"
        self.leases.tick(force=True)
        self.assertEqual(request["state"], "waiting")
        self.m.command.side_effect = lambda cmd, *_: "IDLE" if cmd == "BORROW" else "HELD%"
        self.leases.tick(force=True)
        self.m.command.assert_called_with("BORROW", "one", left["ticket"], left["identity"], "two")
        self.assertEqual(request["state"], "active")
        self.assertEqual(self.leases.blocked, {"two"})
        self.m.jobs["a"]["state"] = "cancelled"
        self.leases.tick(force=True)
        self.assertEqual(request["state"], "released")
        self.assertFalse(self.leases.held)

    def test_cross_host_policy_and_architecture(self):
        ref = self.running("a", "one")
        self.m.inventory.state["architectures"]["two"] = "riscv64"
        with self.assertRaisesRegex(APIError, "architecture"):
            self.reserve("wrong", task=ref, machine="two")
        self.m.inventory.state["pools"]["Default"].remove("two")
        with self.assertRaisesRegex(APIError, "unavailable"):
            self.reserve("forbidden", task=ref, machine="two")
        self.assertEqual(self.leases.rows, [])

    def test_gpu_upgrade_exempts_only_its_own_device(self):
        from cti.dtm_gpu import GpuScheduler
        self.m.gpu.claims.side_effect = lambda: GpuScheduler.claims(self.m.gpu)
        self.m.gpu.m = self.m
        ref = self.running("a", "one", "GPU-1")
        self.running("b", "alias", "GPU-2")
        self.m.command.side_effect = lambda cmd, *_: "SOLE" if cmd == "SOLE" else "HELD%one"
        lease = self.reserve("gpu", task=ref, machine="alias")
        self.assertEqual(lease["state"], "waiting")
        self.assertEqual(lease["gpu_uuid"], "GPU-1")
        self.m.jobs["b"]["tasks"]["1"]["state"] = "returned"
        self.leases.tick(force=True)
        self.assertEqual(lease["state"], "waiting")
        self.m.jobs["b"]["state"] = "completed"
        self.leases.tick(force=True)
        self.assertEqual(lease["state"], "active")
        self.m.command.assert_called_with("SOLE", "one", ref["ticket"], ref["identity"])
        self.assertEqual(self.leases.held, {"one", "alias"})
        self.m.jobs["a"]["tasks"]["1"]["gpu_result"] = {"status": "passed"}
        self.leases.tick(force=True)
        self.assertEqual(lease["state"], "released")
        self.assertFalse(self.leases.held)
        self.assertIn("GPU-1", self.m.gpu.claims())

    def test_task_client_can_release_completed_but_not_queued_assignment(self):
        from dtm.lib import dtm_reservation_client as client
        ref = self.running("a", "one")
        job = self.m.jobs["a"]
        job["group"] = "1"
        data = dict(actor="user", jobs=[job])
        env = dict(DTM_GROUP_ID="1", DTM_TASK_ID="1", OPENCTI_DTM_RUN_KEY="a")
        with patch.dict(os.environ, env):
            self.returned("a")
            self.assertEqual(client.current_task(data, returned=True), (ref, "one"))
            with self.assertRaises(ValueError):
                client.current_task(data)
            job["state"] = "queued"
            job["tasks"]["1"] = dict(identity=ref["identity"], state="queued")
            with self.assertRaises(ValueError):
                client.current_task(data, returned=True)

    def test_classic_gpu_client_borrows_compatible_host(self):
        from dtm.lib import dtm_reservation_client as client

        ref = self.running("a", "one", "GPU-1")
        self.m.jobs["a"]["group"] = "1"
        self.m.gpu.claims.return_value = {"GPU-1": dict(run_key="a", machine="one", state="running")}
        self.m.command.side_effect = lambda cmd, *_: "IDLE" if cmd == "BORROW" else "HELD%"
        snapshot = dict(actor="user", jobs=list(self.m.jobs.values()), reservations=self.leases.rows,
                        performance_hosts=["two", "rv"],
                        machines={h: dict(status="ready", arch="riscv64" if h == "rv" else "x86_64")
                                  for h in ("one", "two", "rv")})

        def request(port, path="pools", body=None):
            return snapshot if path == "pools" else self.leases.change(path, body, "user", False)

        args = Mock(operation="remote", keep_after_return=False, config=None, dtm_port=1, priority=None, info="test", reserve=False)
        env = dict(DTM_GROUP_ID="1", DTM_TASK_ID="1", OPENCTI_DTM_RUN_KEY="a")
        with patch.dict(os.environ, env), patch.object(client, "request", request), patch("sys.stdout", new_callable=StringIO) as out:
            client.acquire(args, ["rv", "two"], 1, 1)
            self.assertEqual(out.getvalue().strip(), "two")
            self.assertEqual(self.leases.rows[0]["task"], ref)
            self.assertEqual(self.leases.held, {"two"})
            client.release(args, "two")
            self.assertFalse(self.leases.held)

    def test_gpu_wrong_claim_or_missing_cpu_assignment(self):
        ref = self.running("a", "one", "GPU-1")
        claim = dict(run_key="other", machine="one", state="running")
        self.m.gpu.claims.return_value = {"GPU-1": claim}
        with self.assertRaises(APIError):
            self.reserve("foreign", task=ref)
        claim.update(run_key="a", state="queued")
        with self.assertRaises(APIError):
            self.reserve("queued", task=ref)
        claim.update(state="running")
        self.m.jobs["a"]["tasks"]["1"]["state"] = "queued"
        with self.assertRaises(APIError):
            self.reserve("unplaced", task=ref)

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
