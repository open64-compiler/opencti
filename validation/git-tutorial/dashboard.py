"""Run the real dashboard on loopback for one private tutorial lab."""

from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

from cti.serve import make_server
from lib.classic_data import perl_literal
from lib.classic_exports import export


def site_start(lab):
    """Keep site commands in the existing mock-SSH fixture's independent store."""
    fixture = Path(__file__).resolve().parents[1] / "classic-web-cutover/start_browser.py"
    print("Start tests: Classic site actions with mock SSH", flush=True)
    # Own the child fixture's journal and Chromium profile even on interruption.
    with TemporaryDirectory(dir="/tmp", prefix="cti-site-") as scratch:
        subprocess.run([sys.executable, "-B", fixture], check=True, env=dict(lab.env, TMPDIR=scratch))


def schedule_options(lab, plan):
    """Register the tutorial options with and without a native binding. No site approval."""
    schedule = lab.root / "tutorial.sched"
    definition = lab.root / "tutorial.json"
    options = perl_literal(str(lab.root / "lno/run.opt"))
    log = perl_literal(str(lab.root / "log.DAY"))
    schedule.write_text(f"new TestInfo OPTIONS=>{options}, DAYS=>[qw(mon)], LOGNAME=>{log};\n1;\n",
                        encoding="latin-1")
    definition.write_text(json.dumps(export("", schedule, Path(lab.env["cti"]))))
    return {"classic_schedules": [f"unbound={definition}", f"lno={definition}"],
            "classic_launch": ["lno=" + plan["id"]]}


@contextmanager
def lab_server(state, **settings):
    # The tutorial process owns a single server. Capture only the launcher
    # threads it starts, before accepting any HTTP requests.
    previous = set(threading.enumerate())
    launchers = []
    try:
        with make_server(0, state, enable_replay=True, **settings) as server:
            launchers = [thread for thread in threading.enumerate()
                         if thread not in previous and thread.name.startswith("opencti-launch-")]
            # server_close must wait for replay handlers to release their sessions.
            server.daemon_threads = False
            listener = threading.Thread(target=server.serve_forever, daemon=True)
            listener.start()
            try:
                yield f"http://127.0.0.1:{server.server_address[1]}"
            finally:
                server.shutdown()
                listener.join()
    finally:
        # server_close signals TestLauncher.close. A running job may still be
        # collecting evidence or removing its container when that call returns.
        for thread in launchers:
            thread.join()


def cancel_group(lab, child):
    """Stop only this lab's process group, including a CLI still starting a session."""
    # A second signal can interrupt shutdown itself. Only a confirmed exit
    # clears this group, independently of the other browser/server group.
    lab.unconfirmed_groups.add(child.pid)
    try:
        # Playwright owns a separate Chromium group. Its SIGTERM handler closes
        # the browser on the first signal and forces it to quit on the second.
        for _ in range(2):
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        # The group leader can exit while a descendant ignores SIGTERM.
        with suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        # wait() only covers the leader. Wait for the last command to release
        # its files before deleting scratch or checking Docker ownership.
        deadline = time.monotonic() + 2
        with suppress(ProcessLookupError):
            while True:
                os.killpg(child.pid, 0)
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Process group {child.pid} is still present after SIGKILL")
                time.sleep(0.01)
        lab.unconfirmed_groups.remove(child.pid)


@contextmanager
def lab_process(lab, command, *, directory, prefix, timeout, cwd=None):
    """Own the child's temporary files even if the child cannot run its finalizers."""
    scratch = TemporaryDirectory(dir=directory, prefix=prefix)
    try:
        with subprocess.Popen(command, cwd=cwd, env=dict(lab.env, TMPDIR=scratch.name), start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            try:
                yield child
                child.stdin.close()
                if child.wait(timeout=timeout):
                    raise subprocess.CalledProcessError(child.returncode, command)
            except BaseException:
                # An interruption must not wait for an outstanding browser POST
                # or the normal shutdown deadline, or lose its original status.
                try:
                    cancel_group(lab, child)
                except OSError as exc:
                    print(f"Could not confirm shutdown of {child.pid}: {exc}", file=sys.stderr)
                finally:
                    # Popen.__exit__ otherwise flushes a partially written request
                    # to the closed pipe and can replace SystemExit with EPIPE.
                    with suppress(BrokenPipeError):
                        child.stdin.close()
                raise
    except BaseException:
        try:
            scratch.cleanup()
        except OSError as exc:
            print(f"Could not remove {scratch.name} during shutdown: {exc}", file=sys.stderr)
        raise
    else:
        scratch.cleanup()


@contextmanager
def replay_server(lab):
    """Open just the retained results in a new interpreter, without adoption or submission."""
    command = [sys.executable, "-Bu", "-m", "validation.git-tutorial.dashboard", lab.store.root]
    with lab_process(lab, command, directory=lab.root, prefix="replay-", timeout=180,
                     cwd=lab.env["cti"]) as server:
        if not select.select([server.stdout], [], [], 30)[0]:
            raise TimeoutError("Restarted dashboard did not report a listening address")
        address = server.stdout.readline().strip()
        if not re.fullmatch(r"http://127\.0\.0\.1:\d+", address):
            raise RuntimeError(f"Unexpected dashboard startup response: {address!r}")
        yield address


@contextmanager
def browser_session(lab, *, replay_only=False, **settings):
    """Give each dashboard a fresh browser process and profile."""
    server = replay_server(lab) if replay_only else lab_server(
        lab.store.root, adoption_config=lab.root / "adoption.json", enable_launcher=True, **settings)
    # Long Docker bind paths can exceed Chromium's Unix socket limit.
    with server as origin:
        command = ["node", Path(__file__).with_name("browser.cjs"), origin]
        with lab_process(lab, command, directory="/tmp", prefix="cti-", timeout=15) as driver:
            def request(action, **params):
                print("Dashboard", action, params.get("test", params.get("attempt")), flush=True)
                print(json.dumps(dict(action=action, **params)), file=driver.stdin, flush=True)
                if not select.select([driver.stdout], [], [], 180)[0]:
                    raise TimeoutError(f"Dashboard {action} did not finish")
                line = driver.stdout.readline()
                if not line:
                    raise RuntimeError(f"Browser exited during {action}. See Playwright output above.")
                response = json.loads(line)
                if "browser_error" in response:
                    raise RuntimeError(f"Dashboard {action} failed: {response['browser_error']}")
                return response

            yield request


if __name__ == "__main__":
    # Unwind lab_server and let handlers release sessions on a group stop.
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))
    with lab_server(Path(sys.argv[1])) as origin:
        print(origin, flush=True)
        sys.stdin.read()
