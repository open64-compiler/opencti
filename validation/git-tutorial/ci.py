"""Run isolated fault injections and both tutorial passes in the ARM64 controller."""

from contextlib import nullcontext, suppress
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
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


class ControllerCancelled(KeyboardInterrupt):
    """Pass a parent stop through unittest without recording an error and continuing."""


def stop_controller(controller, grace):
    """Give the controller time to unwind its browser and server, then stop stragglers."""
    try:
        # Let the controller finish any in-flight Docker create request before
        # it cleans up. Killing the Docker client here can orphan a container.
        controller.terminate()
        with suppress(subprocess.TimeoutExpired):
            controller.wait(timeout=grace)
    finally:
        # The leader can exit first, leaving helpers that ignored TERM.
        with suppress(ProcessLookupError):
            os.killpg(controller.pid, signal.SIGKILL)
        deadline = time.monotonic() + 2
        controller.wait(timeout=2)
        with suppress(ProcessLookupError):
            while True:
                os.killpg(controller.pid, 0)
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Controller group {controller.pid} still present after SIGKILL")
                time.sleep(0.01)


def run_controller(command, *, timeout=300, grace=15):
    """Supervise one timeout fixture under both ci.py and python -m unittest."""
    cancelled = False

    def request_stop(signum, frame):
        # Never throw out of Popen before we own its PID, or interrupt teardown.
        nonlocal cancelled
        cancelled = True

    previous = signal.signal(signal.SIGTERM, request_stop)
    try:
        # Popen.__exit__ would wait without a deadline after a timeout.
        controller = subprocess.Popen(command, start_new_session=True)
        try:
            deadline = time.monotonic() + timeout
            while not cancelled:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    return controller.wait(timeout=min(remaining, 0.05))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if cancelled or controller.returncode is None:
                try:
                    stop_controller(controller, grace)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    print(f"Could not confirm controller shutdown for {controller.pid}: {exc}", file=sys.stderr)
    finally:
        signal.signal(signal.SIGTERM, previous)
        if cancelled:
            raise ControllerCancelled()


class DockerRegressionTest(unittest.TestCase):
    def run(self, result=None):
        # Standard unittest catches SystemExit inside the test and starts the
        # next case. Translate only the parent's SIGTERM outside that boundary.
        try:
            return super().run(result)
        except ControllerCancelled:
            raise SystemExit(143) from None

    def one_case(self, lab):
        self.root = lab.root
        lab.setup()
        with (browser_session(lab) if lab.dashboard else nullcontext()) as lab.browser:
            check.lno(lab)

    def check_probe_interruption(self, kind):
        # Split docker run at the creation boundary. A container that has
        # never started cannot trigger Docker's automatic removal on exit.
        with TemporaryDirectory() as directory:
            marker = Path(directory) / "probe.id"
            shim = Path(directory) / "docker"
            shim.write_text(f"""#!{sys.executable}
import os, signal, subprocess, sys, time
docker = {shutil.which("docker")!r}
if sys.argv[1:2] != ["run"] or not any(arg.startswith("opencti-tutorial-{kind}-probe-") for arg in sys.argv):
    os.execv(docker, sys.argv)
if os.getppid() == {os.getpid()}:
    os.kill({os.getpid()}, signal.SIGTERM)
# The daemon finishes the requested create after the stop arrives.
time.sleep(0.1)
identifier = subprocess.check_output([docker, "create", *sys.argv[2:]])
with open({str(marker)!r}, "wb") as stream:
    stream.write(identifier)
sys.exit(1)
""")
            shim.chmod(0o700)

            def setup(lab):
                self.root = lab.root
                with patch.dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"]):
                    lab.setup()

            previous = signal.signal(signal.SIGTERM, check.terminate)
            try:
                with patch.object(check, "run_examples", setup), self.assertRaises(SystemExit) as stopped:
                    check.main()
            finally:
                signal.signal(signal.SIGTERM, previous)
            if not marker.exists():
                raise stopped.exception
            self.assertEqual(stopped.exception.code, 143)
            identifier = marker.read_text().strip()
            self.assertRegex(identifier, r"^[0-9a-f]{64}$")
            self.assertIsNone(DockerWorker.cli("container", "inspect", identifier, missing=True))
            self.assertFalse(self.root.exists())

    def test_interrupted_during_probe_creation(self):
        for kind in ("gcc", "mount"):
            with self.subTest(kind=kind):
                self.check_probe_interruption(kind)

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

    def check_interrupted_replay(self):
        """Verify the stopped command, saved failure and identity of the unfinished session."""
        # A dead grandchild can still have a PID in the controller, but cannot hold a lock.
        with self.marker.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertTrue(lock.read().strip().isdigit(), "Volume request timed out before cancellation")
        self.assertEqual(len(self.bundles), 1)
        self.assertEqual(len(self.scratch), 2)
        self.assertFalse(list(self.lab.root.glob("replay-*")))
        self.assertFalse([path for path in self.scratch + self.bundles if path.exists()])
        self.assertEqual(self.lab.store.records(), self.saved)
        self.assertEqual(check.attempt_snapshot(self.lab.store, self.attempt), self.original)
        self.assertEqual(len(self.sessions), 1)
        previous, raw = self.sessions[0]
        session = json.loads(raw)
        self.assertEqual(session["session_id"], previous)
        self.assertEqual(session["attempt_id"], self.attempt)
        self.assertIs(session["initialized"], False)
        return previous

    def test_interrupted_replay_after_restart(self):
        self.scratch = []
        self.bundles = []
        self.sessions = []
        injected = threading.Event()
        self.interruption = None
        retried = False

        def observe_scratch(**options):
            directory = TemporaryDirectory(**options)
            self.scratch.append(Path(directory.name))
            return directory

        def record_termination(signum, frame):
            # Identify the injected exception at delivery. Another SIGTERM
            # during process cleanup must stop the runner, not start a retry.
            try:
                check.terminate(signum, frame)
            except SystemExit as stopped:
                if injected.is_set() and self.interruption is None:
                    self.interruption = stopped
                raise

        def restart(lab):
            nonlocal retried
            self.lab = lab
            lab.setup()
            failure = check.application(lab)
            self.attempt = failure[0]
            self.saved = lab.store.records()
            self.original = check.attempt_snapshot(lab.store, self.attempt)
            self.marker = stall_volume_create(lab)
            done = threading.Event()

            def interrupt():
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not done.wait(0.05):
                    if self.marker.exists() and self.marker.stat().st_size:
                        self.bundles.extend(lab.root.glob("replay-*/opencti-capsule-*"))
                        # Cancellation returns no receipt. Record the real session
                        # while the server is waiting for the first volume.
                        registry = lab.store.root / "debug-sessions"
                        self.sessions.extend((p.parent.name, p.read_bytes()) for p in registry.glob("*/session.json"))
                        injected.set()
                        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
                        return

            watcher = threading.Thread(target=interrupt)
            previous_handler = signal.signal(signal.SIGTERM, record_termination)
            try:
                watcher.start()
                with patch.dict(lab.env, PATH=str(lab.root) + os.pathsep + lab.env["PATH"]), \
                        patch("dashboard.TemporaryDirectory", observe_scratch):
                    check.reopen_failure(lab, failure, self.saved, None)
            except SystemExit as stopped:
                if stopped is not self.interruption or lab.unconfirmed_groups:
                    raise
                self.assertEqual(stopped.code, 143)
            else:
                self.fail("Replay completed before the injected interruption")
            finally:
                signal.signal(signal.SIGTERM, previous_handler)
                done.set()
                if watcher.ident is not None:
                    watcher.join()

            # The watcher has stopped and PATH is restored. Only the injected
            # interruption is retried, with real Docker and the same store.
            previous = self.check_interrupted_replay()
            with patch("dashboard.TemporaryDirectory", observe_scratch):
                check.retry_interrupted_replay(lab, failure, self.saved, previous)
            self.assertEqual(len(set(self.scratch)), 4)
            self.assertFalse([path for path in self.scratch if path.exists()])
            self.assertEqual(check.attempt_snapshot(lab.store, self.attempt), self.original)
            retried = True
            print("Retry after interruption reproduced the original GSL failure in a new session.", flush=True)
            raise self.interruption

        with patch.object(check, "run_examples", restart), self.assertRaises(SystemExit) as result:
            check.main(dashboard=True)
        # Propagate an unsafe shutdown or a second SIGTERM with its original status.
        if not retried or result.exception is not self.interruption:
            raise result.exception
        self.assertEqual(result.exception.code, 143)
        self.assertFalse(self.lab.root.exists())

    def check_shutdown_timeout(self, role):
        # Observe the controller's process exit, including unittest's handling of SystemExit.
        # An unrelated SIGTERM cannot pass without the child's post-verification receipt.
        with TemporaryDirectory(prefix="cti-timeout-") as directory:
            receipt = Path(directory) / "verified"
            command = [sys.executable, "-Bu", check.HERE / "shutdown_timeout.py", role, receipt]
            status = run_controller(command)
            self.assertEqual(status, 143)
            self.assertEqual(receipt.read_text(), role)
        print(f"{role} shutdown timeout verified: exit 143, zero retries, original evidence retained.", flush=True)

    def test_browser_shutdown_timeout(self):
        self.check_shutdown_timeout("browser")

    def test_server_shutdown_timeout(self):
        self.check_shutdown_timeout("server")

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
