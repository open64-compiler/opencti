"""No network, email, live site commands or worker resources are needed."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cti.api import APIError
from cti.adoption import private_json
from cti.classic_start import ClassicStart, OUTPUT_LIMIT
from cti.store import atomic_write, canonical, sha256


class SiteLaunch(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.schedule = self.root / "sample schedule"
        self.schedule.write_text("""
new TestInfo OPTIONS=>"/site/alpha/main.opt", VIEW=>"blue", DAYS=>[qw(sun)],
    ACTIONS=>"clean run", WORKDIR=>"/site/alpha/work.DAY", LOGNAME=>"/site/alpha/log.DAY";
new TestInfo OPTIONS=>"/site/beta/main.opt", VIEW=>"green", WRKROOT=>"blue", DAYS=>[qw(fri)],
    ACTIONS=>"clean run", WORKDIR=>"/site/beta/work.DAY", LOGNAME=>"/site/beta/log.DAY";
1;
""")
        self.site = {"schedule": str(self.schedule),
                     "tool": "/opt/Classic Tools/bin/tm-schedule.py",
                     "machines": {"primary": {"alice": ["report@example.test"]}, "secondary": {"bob": []}}}
        self.config = self.root / "config.json"
        self.ssh = self.root / "mock-ssh"
        self.calls = self.root / "argv.jsonl"
        self.ssh.write_text("""#!/usr/bin/env python3
from pathlib import Path
import json, sys, time
with Path(__file__).with_name('argv.jsonl').open('a') as stream:
    print(json.dumps(sys.argv[1:]), file=stream)
time.sleep(0.15)
print("x" * 90000)
print("mock complete", flush=True)
sys.exit(int(Path(__file__).with_name('exit').read_text()))
""")
        self.ssh.chmod(0o700)
        (self.root / "exit").write_text("0")
        mocked = patch("cti.classic_start.SSH", str(self.ssh))
        mocked.start()
        self.addCleanup(mocked.stop)
        self.approve()
        self.body = {"mode": "run", "user": "alice", "machine": "primary",
                     "email": "report@example.test", "row_ids": [self.rows[0]["id"]]}

    def approve(self, **env):
        self.env = dict(os.environ, CTI_PERL="/nonexistent", **env)
        export = subprocess.check_output([sys.executable, "-B", ROOT / "tools/export-classic-schedule",
                                          self.schedule], env=self.env)
        self.schedules = {"nightly": json.loads(export)}
        approval = subprocess.check_output([sys.executable, "-B", ROOT / "bin/tm-schedule.py", "-s",
                                            self.schedule, "--approval"], env=self.env)
        self.site.update(json.loads(approval))
        self.assertEqual(self.site["sha256"], sha256(self.schedule.read_bytes()))
        self.configure()
        self.start = self.open()
        self.rows = self.start.catalog()["schedules"][0]["rows"]

    def worker(self, mode="run", rows=None):
        ids = [row["id"] for row in (rows if rows is not None else self.rows)]
        request = {**self.body, "mode": mode, "email": "", "row_ids": ids}
        command = shlex.split(self.start.preview("nightly", request)["command"])[-1]
        return [sys.executable, "-B", str(ROOT / "bin/tm-schedule.py"), *shlex.split(command)[1:]]

    def configure(self):
        atomic_write(self.config, canonical({"schema": "opencti.classic-start/v1",
                                            "schedules": {"nightly": self.site}}))

    def open(self):
        return ClassicStart(self.config, self.schedules, self.root)

    def wait(self, identifier):
        for _ in range(200):
            row = self.start.status("nightly", identifier)
            if row["status"] != "running":
                return row
            time.sleep(0.025)
        self.fail("Mock SSH did not finish")

    def test_preview_confirm_reconnect_and_concurrent_retries(self):
        preview = self.start.preview("nightly", self.body)
        key = preview["id"]
        self.assertEqual(preview, self.open().status("nightly", key))
        self.assertNotIn("-dryrun", preview["command"])
        self.assertFalse(self.calls.exists())
        with ThreadPoolExecutor(6) as pool:
            replies = list(pool.map(lambda _: self.open().confirm("nightly", key), range(12)))
        self.assertIn("running", [response["status"] for response in replies])
        finished = self.wait(key)
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["returncode"], 0)
        self.assertTrue(finished["truncated"])
        self.assertLessEqual(len(finished["output"]), OUTPUT_LIMIT)
        self.assertTrue(finished["output"].endswith("mock complete\n"))
        self.assertEqual(self.open().confirm("nightly", key), finished)
        invocation, = self.calls.read_text().splitlines()
        argv = json.loads(invocation)
        self.assertEqual(argv[-5:-1], ["-l", "alice", "--", "primary"])
        self.assertIn("-oStrictHostKeyChecking=yes", argv)
        self.assertEqual(shlex.split(argv[-1]), [
            self.site["tool"], "-s", str(self.schedule), "-run", "-no_match", "-ignore_days",
            "--exact-view", "--schedule-sha256", self.site["sha256"], "--launch-sha256", self.site["launch_sha256"],
            "-m", self.body["email"],
            "--", "/site/alpha/main.opt,blue"])
        for path in (self.root / "classic-start" / key).iterdir():
            self.assertFalse(path.stat().st_mode & 0o077)

    def test_receipt_replaced_during_read_never_resubmits(self):
        preview = self.start.preview("nightly", self.body)
        key = preview["id"]
        path = self.root / "classic-start" / key / "status.json"
        done = {**preview, "status": "completed", "returncode": 0}
        def replace_once(item, limit):
            if item == path and private_json(item, limit)["status"] == "preview":
                atomic_write(path, canonical(done))
                raise ValueError("changed while being read")
            return private_json(item, limit)
        with patch("cti.classic_start.private_json", side_effect=replace_once):
            self.assertEqual(self.start.confirm("nightly", key), done)
        path.chmod(0o644)
        with self.assertRaises(APIError):
            self.start.status("nightly", key)
        self.assertFalse(self.calls.exists())

    def test_all_rows_validation_and_disconnected_status(self):
        for code, expected in [(1, "failed"), (255, "unknown")]:
            (self.root / "exit").write_text(str(code))
            body = {**self.body, "row_ids": [row["id"] for row in reversed(self.rows)],
                    "mode": "validate", "email": ""}
            key = self.start.preview("nightly", body)["id"]
            self.start.confirm("nightly", key)
            job = self.wait(key)
            self.assertEqual(job["status"], expected)
            self.assertEqual(self.open().confirm("nightly", key), job)
        commands = [shlex.split(json.loads(line)[-1]) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len(commands), 2)
        for remote in commands:
            self.assertIn("-validate", remote)
            self.assertNotIn("-m", remote)
            self.assertEqual(remote[-2:], ["/site/alpha/main.opt,blue", "/site/beta/main.opt,green"])

    def test_browser_cannot_change_authority_or_send_paths(self):
        off = ClassicStart(None, self.schedules, self.root)
        self.assertFalse(off.catalog()["schedules"][0]["enabled"])
        with self.assertRaises(APIError):
            off.preview("nightly", self.body)
        for override in [{"machine": "secondary"}, {"machine": "-oSendEnv=bad"}, {"user": "bob"},
                         {"email": "outside@example.test"}, {"mode": "-debug"}, {"command": "ignored"},
                         {"schedule": str(self.schedule)}, {"row_ids": ["/site/alpha/main.opt,blue"]},
                         {"row_ids": self.body["row_ids"] * 2}, {"row_ids": []}, {"row_ids": [{}]}]:
            with self.subTest(override=override), self.assertRaises(APIError):
                self.start.preview("nightly", {**self.body, **override})
        with self.assertRaises(APIError):
            self.start.status("nightly", "../status.json")
        key = self.start.preview("nightly", self.body)["id"]
        self.site["sha256"] = "0" * 64
        self.configure()
        for service in [self.start, self.open()]:
            with self.assertRaises(APIError) as caught:
                service.confirm("nightly", key)
            self.assertEqual(caught.exception.status, 409)
        self.assertFalse(self.calls.exists())

    def test_interrupted_running_marker_cannot_relaunch(self):
        row = self.start.preview("nightly", self.body)
        key = row["id"]
        path = self.root / "classic-start" / key / "status.json"
        atomic_write(path, canonical({**row, "status": "running"}))
        self.assertEqual(self.open().confirm("nightly", key)["status"], "unknown")
        self.assertFalse(self.calls.exists())

    def test_reject_public_config_unapproved_destination_and_ambiguous_selection(self):
        self.config.chmod(0o644)
        with self.assertRaises(ValueError):
            self.open()
        original = self.site
        for override in [{"machines": {"alice@secondary": {"bob": []}}}, {"tool": "tm-schedule.py"},
                         {"schedule": "/site/other"}, {"machines": {"primary": {"bob": ["-X"]}}}]:
            self.site = {**original, **override}
            self.configure()
            with self.assertRaises(ValueError):
                self.open()
        self.site = original
        self.configure()
        self.schedules["nightly"]["rows"].append(self.schedules["nightly"]["rows"][0])
        with self.assertRaises(ValueError):
            self.open()

    def test_worker_exact_view_excludes_matching_basename_and_work_root(self):
        # The real dry-run prints the TM command without running it or mailing anyone.
        preview = self.start.preview("nightly", {**self.body, "mode": "dryrun"})
        self.assertIn("-dryrun", preview["command"])
        command = shlex.split(shlex.split(preview["command"])[-1])
        worker = [sys.executable, "-B", ROOT / "bin/tm-schedule.py", *command[1:]]
        def check(args, code):
            result = subprocess.run(args, capture_output=True, text=True, env=dict(os.environ, CTI_PERL="/nonexistent"))
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            return result.stdout + result.stderr
        stdout = check(worker, 0)
        self.assertIn("/site/alpha/main.opt", stdout)
        self.assertNotIn("/site/beta", stdout)
        self.assertIn("test_setting", stdout)
        self.assertIn("no longer match", check([*worker[:-1], "/site/beta/main.opt,blue"], 1))
        self.assertIn("distinct", check([*worker, worker[-1]], 1))
        self.schedule.write_text(self.schedule.read_text() + "# changed\n")
        self.assertIn("revision changed", check(worker, 1))

    def test_approval_binds_expanded_settings_before_any_dispatch(self):
        self.schedule.write_text("""
new TestInfo OPTIONS=>"/site/checked.opt", VIEW=>"", DAYS=>[qw(mon)],
    ACTIONS=>$ENV{SITE_ACTION}, WORKDIR=>$ENV{SITE_WORK}, LOGNAME=>$ENV{SITE_LOG};
1;
""")
        self.approve(SITE_ACTION="clean run", SITE_WORK=str(self.root / "work"), SITE_LOG=str(self.root / "log"))
        command = self.worker("dryrun")
        valid = subprocess.run(command, env=self.env, capture_output=True, text=True)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        for setting in ("SITE_ACTION", "SITE_WORK", "SITE_LOG", "CTI_GROUPS", "CTI_HOME"):
            with self.subTest(setting=setting):
                changed = subprocess.run(command, env={**self.env, setting: "/changed"}, capture_output=True, text=True)
                self.assertNotEqual(changed.returncode, 0)
                self.assertIn("expanded launch settings changed", changed.stderr)
                self.assertNotIn("TM.pl", changed.stdout)
        del self.site["launch_sha256"]
        self.configure()
        with self.assertRaisesRegex(ValueError, "approval"):
            self.open()

    def test_linked_output_blocks_launch_and_reused_regular_output_is_archived(self):
        driver = self.root / "bin/TM.pl"
        driver.parent.mkdir()
        driver.write_text("#!/bin/sh\necho mock-stdout\necho mock-stderr >&2\n")
        driver.chmod(0o700)
        log = self.root / "daily.log"
        stream = self.root / "daily.log.tmout"
        original = self.root / "retained.log"
        original.write_text("previous failure")
        self.schedule.write_text(f"""
new TestInfo OPTIONS=>"/site/smoke.opt", DAYS=>[qw(mon)], ACTIONS=>"run",
    WORKDIR=>"{self.root}/private", LOGNAME=>"{log}";
1;
""")
        self.approve(CTI_HOME=str(self.root))
        command = self.worker()
        for link in (os.symlink, os.link):
            with self.subTest(link=link):
                link(original, stream)
                blocked = subprocess.run(command, env=self.env, text=True, capture_output=True)
                self.assertEqual(blocked.returncode, 1)
                self.assertIn("Refusing a linked", blocked.stderr)
                self.assertNotIn("PID(", blocked.stdout)
                self.assertEqual(original.read_text(), "previous failure")
                self.assertTrue(stream.samefile(original))
                stream.unlink()
        stream.write_text("older TM output")
        result = subprocess.run(command, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stream.read_text(), "mock-stdout\nmock-stderr\n")
        previous, = self.root.glob("daily.log.tmout.previous-*")
        self.assertIn(str(previous), result.stdout)
        self.assertEqual(previous.read_text(), "older TM output")
        self.assertEqual(original.read_text(), "previous failure")

    def test_large_selection_reconstructs_only_the_reviewed_rows(self):
        path = "/site/" + "long-options-directory/" * 4
        self.schedule.write_text("".join(
            f'new TestInfo OPTIONS=>"{path}{i}.opt", VIEW=>"blue", DAYS=>[qw(sun)], '
            f'ACTIONS=>"clean run", WORKDIR=>"/work/{i}", LOGNAME=>"/log/{i}";\n' for i in range(1100)) + "1;\n")
        self.approve()
        for rows in (self.rows, self.rows[1:]):
            command = self.worker("dryrun", rows)
            self.assertIn("--row-indices", command)
            self.assertIn("--selection-sha256", command)
            result = subprocess.run(command, env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count("TM.pl "), len(rows))
            self.assertEqual(f"{path}0.opt" in result.stdout, rows == self.rows)
        command[command.index("--selection-sha256") + 1] = "0" * 64
        changed = subprocess.run(command, env=self.env, text=True, capture_output=True)
        self.assertEqual(changed.returncode, 1)
        self.assertIn("selected schedule rows changed", changed.stderr)
        self.assertNotIn("TM.pl", changed.stdout)


if __name__ == "__main__":
    unittest.main()
