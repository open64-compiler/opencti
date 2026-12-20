"""Cancel the standalone tutorial runner in a private Linux PID namespace."""

import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryFile
import time
import unittest


HERE = Path(__file__).resolve().parent
SCRATCH = Path(os.environ["TMPDIR"])


def processes():
    # Check the whole controller namespace. A detached Chromium or a helper
    # reparented to docker-init no longer appears under the unittest parent.
    return {int(path.name) for path in Path("/proc").glob("[0-9]*")} - {1, os.getpid()}


def commands():
    for pid in processes():
        proc = Path("/proc") / str(pid)
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
            # Alpine's Chromium shell launcher briefly has the same arguments.
            if b"--remote-debugging-pipe" in args and (proc / "exe").readlink().name not in {"chromium", "chrome"}:
                continue
            yield args
        except (FileNotFoundError, ProcessLookupError):
            pass


def docker_resources():
    def listing(*args):
        return set(subprocess.check_output(["docker", *args], text=True, timeout=5).splitlines())

    # Include created and stopped containers, even if a worker never recorded its ID.
    return {
        "containers": listing("container", "ls", "--all", "--no-trunc", "--quiet"),
        "volumes": listing("volume", "ls", "--quiet"),
        "tags": listing("image", "ls", "--filter", "reference=opencti:git-tutorial-*",
                        "--format", "{{.Repository}}:{{.Tag}}"),
    }


def launching(stage):
    active = list(commands())
    if not any(args[2:4] == [os.fsencode(HERE / "shutdown_timeout.py"), b"browser"] for args in active):
        return False
    if stage == "Docker setup":
        return any(args[:3] == [b"docker", b"run", b"--rm"] and
                   any(arg.startswith(b"opencti-tutorial-gcc-probe-") for arg in args) for args in active)
    # Wait for Playwright to start Chromium, not just the Node driver.
    return (any(b"validation.git-tutorial.dashboard" in args for args in active)
            and any(os.fsencode(HERE / "browser.cjs") in args for args in active)
            and any(b"--remote-debugging-pipe" in args for args in active))


class ParentCancellationTest(unittest.TestCase):
    def cancel(self, stage):
        self.assertEqual(os.getppid(), 1, "Run in the dedicated Docker controller with --init")
        self.assertFalse(processes())
        self.assertEqual(list(SCRATCH.iterdir()), [])
        profiles = set(Path("/tmp").glob("cti-*"))
        before = docker_resources()
        command = [sys.executable, "-Bu", "-m", "unittest", "-v",
                   "ci.DockerRegressionTest.test_browser_shutdown_timeout",
                   "ci.DockerRegressionTest.test_server_shutdown_timeout"]
        # A pipe held open by an orphan must not make the observer hang.
        with TemporaryFile(dir="/tmp") as log:
            parent = subprocess.Popen(command, cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 180
                while parent.poll() is None and time.monotonic() < deadline:
                    if launching(stage):
                        break
                    time.sleep(0.01)
                else:
                    self.fail(f"Did not observe {stage} launch before timeout or exit {parent.returncode}")
                self.assertFalse(list(SCRATCH.glob("opencti-git-*/volume.pid")))
                parent.send_signal(signal.SIGTERM)
                self.assertEqual(parent.wait(timeout=25), 143)

                # Check before Docker tears down the PID namespace. Allow init
                # to reap any last zombies, without signalling any descendant.
                deadline = time.monotonic() + 2
                while processes() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(processes(), set())
                for kind, current in docker_resources().items():
                    self.assertFalse(current - before[kind], f"Retained {kind}: {current - before[kind]}")
                self.assertFalse(set(Path("/tmp").glob("cti-*")) - profiles)
                self.assertEqual(list(SCRATCH.iterdir()), [])
                log.seek(0)
                output = log.read().decode(errors="replace")
                self.assertIn("test_browser_shutdown_timeout", output)
                for unexpected in ("test_server_shutdown_timeout", "shutdown timeout verified",
                                   "retry after interruption", "could not confirm", "cleanup failed",
                                   "traceback (most recent call last)", "failed ("):
                    self.assertNotIn(unexpected, output.lower())
                if stage == "Docker setup":
                    self.assertNotIn("Enrolled ", output)
                else:
                    self.assertIn("Applications/GSLConst DiffPgmOut", output)
            except BaseException:
                if parent.poll() is None:
                    parent.terminate()
                    try:
                        parent.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        parent.kill()
                        parent.wait(timeout=2)
                log.seek(0)
                print(log.read().decode(errors="replace"), file=sys.stderr)
                raise
        print(f"Parent-only SIGTERM during {stage} verified: exit 143, no next case, "
              "no orphaned processes, containers, volumes or lab tags.", file=sys.stderr, flush=True)

    def test_docker_setup(self):
        self.cancel("Docker setup")

    def test_browser_launch(self):
        self.cancel("browser launch")


if __name__ == "__main__":
    unittest.main(verbosity=2, failfast=True)
