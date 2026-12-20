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

    def process(self, program, timeout=5):
        return dashboard.lab_process([sys.executable, "-Bu", "-c", program], os.environ,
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

    def test_normal_shutdown_timeout_still_fails_and_cleans_up(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with self.process("import time; time.sleep(20)", timeout=0.05) as child:
                pass
        self.assertIsNotNone(child.returncode)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_scratch_error_reports_path_and_preserves_exit_status(self):
        errors = StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as stopped, \
                patch.object(TemporaryDirectory, "cleanup", side_effect=OSError("busy")):
            with self.process("import sys; sys.stdin.read()") as child:
                check.terminate(signal.SIGTERM, None)
        self.assertEqual(stopped.exception.code, 143)
        self.assertIsNotNone(child.returncode)
        self.assertIn(str(self.root), errors.getvalue())
        self.assertIn("busy", errors.getvalue())
