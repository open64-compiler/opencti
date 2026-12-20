"""Exercise the tutorial's child processes without Docker or a listening socket."""

from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check
import dashboard


class ShutdownTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lab = check.Lab(self.root)

    def process(self, program, timeout=5):
        return dashboard.lab_process(self.lab, [sys.executable, "-Bu", "-c", program],
                                     directory=self.root, prefix="replay-", timeout=timeout)

    def test_interrupt_stops_child_even_if_leader_exits_first(self):
        # The helper holds stdout open after its parent exits. EOF proves it
        # stopped, even on systems where its PID has not yet been reaped.
        helper = """
import signal, tempfile, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print(tempfile.mkdtemp(prefix="opencti-capsule-"), flush=True)
time.sleep(20)
"""
        leader = f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {helper!r}])
sys.stdin.read()
"""
        with self.assertRaises(SystemExit) as stopped:
            with self.process(leader) as child:
                self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                capsule = Path(child.stdout.readline().strip())
                self.assertEqual(capsule.parent.parent, self.root)
                self.assertTrue(capsule.is_dir())
                pipe = os.fdopen(os.dup(child.stdout.fileno()), "rb")
                self.addCleanup(pipe.close)
                # A signal can arrive between writing a request and flushing it.
                child.stdin.write("partial")
                check.terminate(signal.SIGTERM, None)
        self.assertEqual(stopped.exception.code, 143)
        self.assertIsNotNone(child.returncode)
        self.assertTrue(select.select([pipe], [], [], 1)[0])
        self.assertEqual(pipe.read(1), b"")
        self.assertEqual(list(self.root.iterdir()), [])

    def check_unconfirmed_group(self, role, error):
        self.lab.store = check.Store.create(self.root / "results")
        records = self.lab.store.records()
        errors = StringIO()
        killpg = os.killpg
        interruption = SystemExit(143)

        def probe(group, sig):
            # Keep all real termination signals. Fail only the final liveness probe.
            if sig == 0 and group == target:
                raise error
            return killpg(group, sig)

        reader = "import sys; sys.stdin.read()"
        with redirect_stderr(errors), self.assertRaises(SystemExit) as stopped, patch.object(os, "killpg", probe):
            with self.process(reader) as server, self.process(reader) as browser:
                target = browser.pid if role == "browser" else server.pid
                raise interruption
        self.assertIs(stopped.exception, interruption)
        self.assertEqual(stopped.exception.code, 143)
        self.assertEqual(self.lab.unconfirmed_groups, {target})
        self.assertIn(f"Could not confirm shutdown of {target}", errors.getvalue())
        self.assertFalse(list(self.root.glob("replay-*")))

        # Even an empty registry and successful Docker inspection cannot authorize reuse.
        with patch.object(check, "release_resources", return_value=True) as release, \
                patch.object(check, "reopen_failure") as reopen, patch.object(self.lab, "remove_images") as remove, \
                redirect_stderr(errors):
            with self.assertRaisesRegex(RuntimeError, f"unconfirmed process groups.*{target}"):
                check.retry_interrupted_replay(self.lab, ("attempt", "revision", b"diff"), records, "old")
            self.assertFalse(self.lab.close())
        release.assert_not_called()
        reopen.assert_not_called()
        remove.assert_not_called()
        self.assertIn(str(self.root), errors.getvalue())
        self.assertEqual(self.lab.store.records(), records)

    def test_browser_shutdown_error_blocks_retry_after_server_stops(self):
        self.check_unconfirmed_group("browser", PermissionError("probe denied"))

    def test_server_shutdown_timeout_blocks_retry_after_browser_stops(self):
        self.check_unconfirmed_group("server", TimeoutError("group still present"))

    def test_second_stop_during_probe_preserves_signal_and_blocks_cleanup(self):
        killpg = os.killpg
        second = SystemExit(143)

        def interrupt_probe(group, sig):
            if sig == 0:
                raise second
            return killpg(group, sig)

        with patch.object(os, "killpg", interrupt_probe), self.assertRaises(SystemExit) as stopped:
            with self.process("import sys; sys.stdin.read()") as child:
                child.stdin.write("partial")
                check.terminate(signal.SIGTERM, None)
        self.assertIs(stopped.exception, second)
        self.assertEqual(self.lab.unconfirmed_groups, {child.pid})
        with redirect_stderr(StringIO()):
            self.assertFalse(self.lab.close())
        self.assertTrue(self.root.is_dir())

    def test_normal_shutdown_timeout_still_fails_and_cleans_up(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with self.process("import time; time.sleep(20)", timeout=0.05) as child:
                pass
        self.assertIsNotNone(child.returncode)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_scratch_error_reports_path_and_preserves_exit_status(self):
        errors = StringIO()
        # Fail only the runner's cleanup. The fixture still owns the real
        # directory and removes it once the simulated failure is over.
        with TemporaryDirectory(dir=self.root) as scratch, redirect_stderr(errors), \
                self.assertRaises(SystemExit) as stopped, \
                patch.object(dashboard, "TemporaryDirectory") as temporary:
            temporary.return_value.name = scratch
            temporary.return_value.cleanup.side_effect = OSError("busy")
            with self.process("import sys; sys.stdin.read()") as child:
                check.terminate(signal.SIGTERM, None)
        self.assertEqual(stopped.exception.code, 143)
        self.assertIsNotNone(child.returncode)
        self.assertFalse(Path(scratch).exists())
        self.assertIn(scratch, errors.getvalue())
        self.assertIn("busy", errors.getvalue())
