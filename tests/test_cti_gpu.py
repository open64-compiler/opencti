"""Reservation client, journal, and scheduler adapter integration tests."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

CLI = Path(__file__).resolve().parents[1] / "tools" / "cti-gpu"
REQUEST = "opencti.reservation-request/v1"

FAKE_SLURM = r"""
import json
import os
from pathlib import Path
import pwd
import sys

command = Path(sys.argv[0]).name
args = sys.argv[1:]
path = Path(os.environ["FAKE_SLURM_STATE"])
database = json.loads(path.read_text())
jobs = database["jobs"]
user = pwd.getpwuid(os.getuid()).pw_name

def option(name):
    return next((arg.split("=", 1)[1] for arg in args if arg.startswith(name + "=")), None)

if option("--clusters") != "test-cluster":
    sys.exit(10)
if command == "sbatch":
    number = str(len(jobs) + 101)
    jobs[number] = {
        "name": option("--job-name"), "state": "PENDING", "args": args,
        "batch": sys.stdin.read(),
    }
    path.write_text(json.dumps(database))
    if database.get("lose_reply"):
        sys.exit(1)
    print(f"{number};test-cluster")
elif command == "squeue":
    if database.get("query_error"):
        sys.exit(1)
    for number, job in jobs.items():
        if job["name"] == option("--job-name") and job["state"] in {
            "PENDING", "RUNNING", "COMPLETING",
        }:
            print(f'{number}|{user}|{job["name"]}|{job["state"]}|Resources')
elif command == "sacct":
    for number, job in jobs.items():
        if option("--jobs") in (None, number):
            print(f'{number}|{user}|{job["name"]}|test-cluster|{job["state"]}|0:0')
elif command == "scancel":
    assert option("--user") == user
    assert option("--job-name") == jobs[args[-1]]["name"]
    database["cancel_calls"].append(args[-1])
    path.write_text(json.dumps(database))
"""

FAKE_SSH = r"""
import os
import subprocess
import sys

assert sys.argv[-2:] == ["h20", "cti-gpu gateway"]
sys.exit(subprocess.call([
    os.environ["GPU_CLI"], "--config", os.environ["GPU_CONFIG"],
    "--state-dir", os.environ["GPU_STATE"], "gateway"
]))
"""


class ReservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.work = root / "staging" / "attempt 'one';"
        self.work.mkdir(parents=True)
        self.entry = self.work / "run.py"
        self.entry.write_text("#!/usr/bin/env python3\nraise SystemExit(42)\n")
        self.entry.chmod(0o700)
        self.config = root / "profiles.json"
        self.config.write_text(json.dumps({"profiles": {"gpu-bench": {
            "cluster": "test-cluster", "partition": "h20", "account": "opencti",
            "node": "h20-01", "staging_root": str(self.work.parent), "max_time_minutes": 60,
        }}}))
        self.state_dir = root / "journal"
        self.commands = root / "bin"
        self.commands.mkdir()
        for command in ("sbatch", "squeue", "sacct", "scancel", "ssh"):
            utility = self.commands / command
            utility.write_text(f"#!{sys.executable}\n" + (FAKE_SSH if command == "ssh" else FAKE_SLURM))
            utility.chmod(0o700)
        self.slurm = root / "slurm.json"
        self.set_slurm({"jobs": {}, "cancel_calls": []})
        self.env = {
            **os.environ, "PATH": f"{self.commands}{os.pathsep}{os.environ['PATH']}",
            "FAKE_SLURM_STATE": str(self.slurm), "GPU_CLI": str(CLI),
            "GPU_CONFIG": str(self.config), "GPU_STATE": str(self.state_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.id = str(uuid.uuid4())

    def scheduler(self):
        return json.loads(self.slurm.read_text())

    def set_slurm(self, state):
        self.slurm.write_text(json.dumps(state))

    def scheduler_state(self, job_id, state):
        data = self.scheduler()
        data["jobs"][job_id]["state"] = state
        self.set_slurm(data)

    def cli(self, *args, payload=None, local=False):
        options = ["--config", self.config, "--state-dir", self.state_dir] if local else ["--host", "h20"]
        result = subprocess.run(
            [CLI, *options, *args], env=self.env, input=payload, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def request(self, operation, reservation_id=None, job=None):
        request = {"schema": REQUEST, "profile": "gpu-bench", "operation": operation}
        if operation != "list":
            request["reservation_id"] = reservation_id or self.id
        if operation == "submit":
            request["job"] = job or {"work_dir": str(self.work), "argv": [str(self.entry)], "time_minutes": 5}
        return json.loads(self.cli("request", payload=json.dumps(request)).stdout)

    def worker(self):
        self.cli("worker", "--once", local=True)

    def test_manual_and_machine_operations_share_durable_queue_and_release(self):
        first = self.cli(
            "submit", "--profile", "gpu-bench", "--reservation-id", self.id,
            "--work-dir", self.work, "--time-minutes", "5", "--", self.entry,
        )
        self.assertEqual(json.loads(first.stdout)["reservation"]["state"], "submitting")
        self.assertEqual(self.request("submit")["reservation"]["reservation_id"], self.id)
        second_id = str(uuid.uuid4())
        self.request("submit", second_id)
        self.worker()
        jobs = self.scheduler()["jobs"]
        self.assertEqual(set(jobs), {"101", "102"})
        self.assertTrue({
            "--exclusive", "--gres=gpu:8", "--mem=0", "--time=5", "--nodes=1",
            "--partition=h20", "--account=opencti", "--nodelist=h20-01",
            f"--chdir={self.work.resolve()}", "--no-requeue",
        }.issubset(jobs["101"]["args"]))
        batch = subprocess.run(["/bin/sh"], input=jobs["101"]["batch"], text=True, env=self.env, timeout=10)
        self.assertEqual(batch.returncode, 42)

        self.scheduler_state("101", "RUNNING")
        self.worker()
        entries = {entry["reservation_id"]: entry for entry in self.request("list")["reservations"]}
        self.assertEqual(entries[self.id]["allocation"], "held")
        self.assertEqual(entries[second_id]["slurm"]["reason"], "Resources")
        self.scheduler_state("101", "COMPLETING")
        self.worker()
        self.assertEqual(self.request("get")["reservation"]["allocation"], "held")
        self.scheduler_state("101", "TIMEOUT")
        self.scheduler_state("102", "RUNNING")
        self.worker()
        self.assertEqual(self.request("get")["reservation"]["state"], "timed_out")
        self.assertEqual(self.request("list")["reservations"][0]["reservation_id"], second_id)

    def test_lost_submission_reply_reconciles_without_duplicate_dispatch(self):
        self.set_slurm({**self.scheduler(), "lose_reply": True, "query_error": True})
        self.request("submit")
        self.worker()
        self.assertEqual(self.request("get")["reservation"]["state"], "submitting")
        self.assertTrue(self.request("cancel")["reservation"]["cancel_requested"])
        self.assertTrue(self.request("submit")["ok"])
        self.set_slurm({**self.scheduler(), "query_error": False})
        self.worker()
        self.worker()
        self.assertEqual(list(self.scheduler()["jobs"]), ["101"])
        self.assertEqual(self.scheduler()["cancel_calls"], ["101"])
        self.assertEqual(self.request("get")["reservation"]["state"], "queued")
        self.scheduler_state("101", "CANCELLED")
        self.worker()
        snapshot = self.request("get")["reservation"]
        self.assertEqual((snapshot["state"], snapshot["allocation"]), ("cancelled", "released"))
        with sqlite3.connect(self.state_dir / "reservations.sqlite3") as db:
            actions = [row[0] for row in db.execute("SELECT action FROM transition ORDER BY seq")]
        self.assertEqual(actions, [
            "accepted", "dispatch_claimed", "cancel_requested",
            "scheduler_observed", "scheduler_cancel_requested", "scheduler_observed",
        ])

    def test_cancel_before_dispatch_and_conflicting_retry(self):
        self.request("submit")
        rejected = self.request("submit", job={
            "work_dir": str(self.work), "argv": [str(self.entry)], "time_minutes": 6,
        })
        self.assertEqual(rejected["error"]["code"], "id_conflict")
        self.assertEqual(self.request("cancel")["reservation"]["state"], "cancelled")
        self.worker()
        self.assertEqual(self.scheduler()["jobs"], {})
        self.assertEqual(self.request("list")["reservations"], [])

    def test_deadline_or_completion_wins_cancellation_race(self):
        self.request("submit")
        self.worker()
        self.request("cancel")
        self.scheduler_state("101", "COMPLETED")
        self.worker()
        final = self.request("get")["reservation"]
        self.assertEqual((final["state"], final["allocation"]), ("completed", "released"))
        self.assertEqual(self.scheduler()["cancel_calls"], [])

    def test_scheduler_failure_keeps_last_observation(self):
        self.request("submit")
        self.worker()
        before = self.request("get")["reservation"]
        self.set_slurm({**self.scheduler(), "query_error": True})
        self.worker()
        latest = self.request("get")["reservation"]
        self.assertEqual(latest, {**before, "observation": "stale"})

    def test_profile_limit_and_staging_path_are_enforced(self):
        job = {"work_dir": str(self.work), "argv": [str(self.entry)], "time_minutes": 61}
        self.assertEqual(self.request("submit", job=job)["error"]["code"], "policy_rejected")
        job.update(time_minutes=1, argv=["/bin/sh"])
        self.assertEqual(self.request("submit", job=job)["error"]["code"], "forbidden")


if __name__ == "__main__":
    unittest.main()
