"""Run the real dashboard on loopback for one private tutorial lab."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading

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


@contextmanager
def replay_server(lab):
    """Open just the retained results in a new interpreter, without adoption or submission."""
    command = [sys.executable, "-Bu", "-m", "validation.git-tutorial.dashboard", lab.store.root]
    with subprocess.Popen(command, cwd=lab.env["cti"], env=lab.env, start_new_session=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as server:
        try:
            if not select.select([server.stdout], [], [], 30)[0]:
                raise TimeoutError("Restarted dashboard did not report a listening address")
            address = server.stdout.readline().strip()
            if not re.fullmatch(r"http://127\.0\.0\.1:\d+", address):
                raise RuntimeError(f"Unexpected dashboard startup response: {address!r}")
            yield address
        finally:
            # EOF lets the child drain any replay still running when the browser closed.
            server.stdin.close()
            try:
                server.wait(timeout=180)
            except subprocess.TimeoutExpired:
                server.kill()
                raise
        if server.returncode:
            raise subprocess.CalledProcessError(server.returncode, command)


@contextmanager
def browser_session(lab, *, replay_only=False, **settings):
    """Give each dashboard a fresh browser process and profile."""
    server = replay_server(lab) if replay_only else lab_server(
        lab.store.root, adoption_config=lab.root / "adoption.json", enable_launcher=True, **settings)
    # Long Docker bind paths can exceed Chromium's Unix socket limit.
    with server as origin, TemporaryDirectory(dir="/tmp", prefix="cti-") as scratch:
        command = ["node", Path(__file__).with_name("browser.cjs"), origin]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, env=dict(lab.env, TMPDIR=scratch)) as driver:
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

            try:
                yield request
            finally:
                driver.stdin.close()
                try:
                    driver.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    driver.kill()
                    driver.wait()
            if driver.returncode:
                raise subprocess.CalledProcessError(driver.returncode, command)


if __name__ == "__main__":
    with lab_server(Path(sys.argv[1])) as origin:
        print(origin, flush=True)
        sys.stdin.read()
