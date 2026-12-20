"""Run the timeout supervisor and real process groups without Docker."""

import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import ci


class ControllerTest(unittest.TestCase):
    def test_standalone_parent_stop_reaps_group_and_skips_next_case(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            # Exercise stock unittest's exception handling with only the
            # expensive Docker controller replaced. Its helper ignores TERM.
            (root / "shutdown_timeout.py").write_text("""
import os, signal, subprocess, sys, time
from pathlib import Path
role, receipt = sys.argv[1:]
def stop(*_):
    # Even a matching receipt and status cannot turn a user stop into a pass.
    Path(receipt).write_text(role)
    sys.exit(143)
signal.signal(signal.SIGTERM, stop)
subprocess.Popen([sys.executable, "-c", '''
import os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print(sys.argv[1], os.getpgrp(), flush=True)
time.sleep(10)
''', role])
time.sleep(10)
""")
            program = """
import check, unittest
from pathlib import Path
check.HERE = Path.cwd()
unittest.main(module=None)
"""
            command = [sys.executable, "-Bu", "-c", program,
                       "ci.DockerRegressionTest.test_browser_shutdown_timeout",
                       "ci.DockerRegressionTest.test_server_shutdown_timeout"]
            env = dict(os.environ, TMPDIR=directory, PYTHONPATH=str(Path(__file__).resolve().parent))
            parent = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, text=True)
            try:
                self.assertTrue(select.select([parent.stdout], [], [], 5)[0])
                role, group = parent.stdout.readline().split()
                self.assertEqual(role, "browser")
                self.assertNotEqual(int(group), os.getpgrp())
                parent.send_signal(signal.SIGTERM)
                self.assertEqual(parent.wait(timeout=5), 143)
                # EOF proves the helper released the pipe even if PID 1
                # has not yet reaped it. A second case would print its role.
                self.assertTrue(select.select([parent.stdout], [], [], 1)[0])
                self.assertEqual(parent.stdout.read(1), "")
                self.assertFalse(list(root.glob("cti-timeout-*")))
            finally:
                if parent.poll() is None:
                    parent.kill()
                    parent.wait(timeout=2)
                parent.stdout.close()

    def test_deadline_kills_term_resistant_controller_and_preserves_timeout(self):
        command = [sys.executable, "-Bu", "-c", """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("ready")
time.sleep(10)
"""]
        child = subprocess.Popen(command, start_new_session=True, stdout=subprocess.PIPE)
        previous = signal.getsignal(signal.SIGTERM)
        try:
            self.assertTrue(select.select([child.stdout], [], [], 5)[0])
            self.assertEqual(child.stdout.readline(), b"ready\n")
            start = time.monotonic()
            with patch.object(ci.subprocess, "Popen", return_value=child), \
                    patch.object(child, "wait", wraps=child.wait) as wait, \
                    self.assertRaises(subprocess.TimeoutExpired) as stopped:
                ci.run_controller(command, timeout=0.05, grace=0.05)
            self.assertEqual(stopped.exception.timeout, 0.05)
            self.assertEqual(child.returncode, -signal.SIGKILL)
            self.assertLess(time.monotonic() - start, 3)
            self.assertTrue(all(call.kwargs.get("timeout") is not None for call in wait.call_args_list))
            self.assertIs(signal.getsignal(signal.SIGTERM), previous)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            child.stdout.close()

    def test_normal_exit_restores_signal_handler(self):
        previous = signal.getsignal(signal.SIGTERM)
        self.assertEqual(ci.run_controller([sys.executable, "-c", "import sys; sys.exit(143)"]), 143)
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)
