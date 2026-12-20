"""Run isolated fault injections and both tutorial passes in the ARM64 controller."""

from contextlib import nullcontext
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import check
from cti import native_harness
from cti.backends.docker import DockerWorker
from dashboard import browser_session


def stall_volume_create(lab):
    """Keep the first replay volume request in flight without ever creating it."""
    marker = lab.root / "volume.pid"
    shim = lab.root / "docker"
    shim.write_text(f"""#!{sys.executable}
import fcntl, os, signal, sys, time
if sys.argv[1:3] != ["volume", "create"]:
    os.execv({shutil.which("docker")!r}, sys.argv)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open({str(marker)!r}, "w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print(os.getpid(), file=lock, flush=True)
    time.sleep(40)
    print("timed out", file=lock)
sys.exit(1)
""")
    shim.chmod(0o700)
    return marker


class ControllerResult(unittest.TextTestResult):
    def addError(self, test, err):
        # An external SIGTERM must stop the controller, even during a regression.
        if isinstance(err[1], SystemExit):
            raise err[1]
        super().addError(test, err)


class DockerRegressionTest(unittest.TestCase):
    def one_case(self, lab):
        self.root = lab.root
        lab.setup()
        with (browser_session(lab) if lab.dashboard else nullcontext()) as lab.browser:
            check.lno(lab)

    def test_interrupted_before_container_id_commit(self):
        create = DockerWorker.create
        created = []

        def interrupt(worker, name, owner, scope, *args):
            create(worker, name, owner, scope, *args)
            container = worker.inspect(name, owner, scope)
            created.append((worker, name, owner, scope, container.id))
            signal.raise_signal(signal.SIGTERM)

        with patch.object(check, "run_examples", self.one_case), patch.object(DockerWorker, "create", interrupt):
            with self.assertRaises(SystemExit) as result:
                check.main()
        self.assertEqual(result.exception.code, 143)
        (worker, name, owner, scope, identifier), = created
        self.assertIsNone(worker.inspect(name, owner, scope, identifier))
        self.assertFalse(self.root.exists())

    def test_interrupted_replay_after_restart(self):
        scratch = []
        bundles = []
        sessions = []
        injected = threading.Event()
        interruption = None
        retried = False

        def observe_scratch(**options):
            directory = TemporaryDirectory(**options)
            scratch.append(Path(directory.name))
            return directory

        def record_termination(signum, frame):
            # Identify the injected exception at delivery. Another SIGTERM
            # during process cleanup must stop the runner, not start a retry.
            nonlocal interruption
            try:
                check.terminate(signum, frame)
            except SystemExit as stopped:
                if injected.is_set() and interruption is None:
                    interruption = stopped
                raise

        def restart(lab):
            nonlocal retried
            self.root = lab.root
            lab.setup()
            failure = check.application(lab)
            saved = lab.store.records()
            original = check.attempt_snapshot(lab.store, failure[0])
            marker = stall_volume_create(lab)
            done = threading.Event()

            def interrupt():
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not done.wait(0.05):
                    if marker.exists() and marker.stat().st_size:
                        bundles.extend(lab.root.glob("replay-*/opencti-capsule-*"))
                        # Cancellation returns no receipt. Record the real session
                        # while the server is waiting for the first volume.
                        registry = lab.store.root / "debug-sessions"
                        sessions.extend((p.parent.name, p.read_bytes()) for p in registry.glob("*/session.json"))
                        injected.set()
                        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
                        return

            watcher = threading.Thread(target=interrupt)
            previous_handler = signal.signal(signal.SIGTERM, record_termination)
            try:
                watcher.start()
                with patch.dict(lab.env, PATH=str(lab.root) + os.pathsep + lab.env["PATH"]), \
                        patch("dashboard.TemporaryDirectory", observe_scratch):
                    check.reopen_failure(lab, failure, saved, None)
            except SystemExit as stopped:
                if stopped is not interruption or lab.unconfirmed_groups:
                    raise
                self.assertEqual(stopped.code, 143)
            else:
                self.fail("Replay completed before the injected interruption")
            finally:
                signal.signal(signal.SIGTERM, previous_handler)
                done.set()
                if watcher.ident is not None:
                    watcher.join()

            # Check before Lab.close can remove the evidence. A dead grandchild
            # can still have a PID in the controller, but cannot hold a lock.
            with marker.open() as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertTrue(lock.read().strip().isdigit(), "Volume request timed out before cancellation")
            self.assertEqual(len(bundles), 1)
            self.assertEqual(len(scratch), 2)
            self.assertFalse(list(lab.root.glob("replay-*")))
            self.assertFalse([path for path in scratch + bundles if path.exists()])
            self.assertEqual(lab.store.records(), saved)
            self.assertEqual(check.attempt_snapshot(lab.store, failure[0]), original)

            # The watcher has stopped and PATH is restored. Only the injected
            # interruption is retried, with real Docker and the same store.
            self.assertEqual(len(sessions), 1)
            previous, raw = sessions[0]
            session = json.loads(raw)
            self.assertEqual(session["session_id"], previous)
            self.assertEqual(session["attempt_id"], failure[0])
            self.assertIs(session["initialized"], False)
            with patch("dashboard.TemporaryDirectory", observe_scratch):
                check.retry_interrupted_replay(lab, failure, saved, previous)
            self.assertEqual(len(set(scratch)), 4)
            self.assertFalse([path for path in scratch if path.exists()])
            self.assertEqual(check.attempt_snapshot(lab.store, failure[0]), original)
            retried = True
            print("Retry after interruption reproduced the original GSL failure in a new session.", flush=True)
            raise interruption

        with patch.object(check, "run_examples", restart), self.assertRaises(SystemExit) as result:
            check.main(dashboard=True)
        # Propagate an unsafe shutdown or a second SIGTERM with its original status.
        if not retried or result.exception is not interruption:
            raise result.exception
        self.assertEqual(result.exception.code, 143)
        self.assertFalse(self.root.exists())

    def test_dashboard_rejects_unfinished_run(self):
        # The attempt already has a success tag and artifacts at this boundary.
        def fail_after_collection(boundary):
            if boundary == "after_collection":
                raise OSError("injected post-collection error")

        with patch.object(check, "run_examples", self.one_case), \
                patch.object(native_harness, "dispatch_boundary", fail_after_collection):
            with self.assertRaisesRegex(RuntimeError, r"(?s)Launcher error for .*injected post-collection error"):
                check.main(dashboard=True)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, check.terminate)
    loader = unittest.defaultTestLoader
    suite = loader.discover(str(check.HERE))
    suite.addTests(loader.loadTestsFromTestCase(DockerRegressionTest))
    if not unittest.TextTestRunner(verbosity=2, resultclass=ControllerResult).run(suite).wasSuccessful():
        raise SystemExit(1)
    check.main()
    check.main(dashboard=True)
