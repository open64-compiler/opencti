"""Run the real dashboard on loopback for one private tutorial lab."""

from contextlib import contextmanager
import json
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from cti.serve import make_server


@contextmanager
def browser_session(lab):
    """Keep the enrollment receipt open while the operator CLI pins the plan."""
    with make_server(0, lab.store.root, adoption_config=lab.root / "adoption.json",
                     enable_launcher=True, enable_replay=True) as server:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            command = ["node", Path(__file__).with_name("browser.cjs"), origin]
            # Long Docker bind paths can exceed Chromium's Unix socket limit.
            # Keep its profile off the shared worker mount.
            with TemporaryDirectory(dir="/tmp", prefix="cti-") as scratch, \
                    subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, env=dict(lab.env, TMPDIR=scratch)) as driver:
                def request(action, **params):
                    print("Dashboard", action, params.get("test", params.get("attempt")), flush=True)
                    print(json.dumps(dict(action=action, **params)), file=driver.stdin, flush=True)
                    if not select.select([driver.stdout], [], [], 180)[0]:
                        raise TimeoutError(f"Dashboard {action} did not finish")
                    line = driver.stdout.readline()
                    if not line:
                        raise RuntimeError(f"Browser exited during {action}. See Playwright output above.")
                    return json.loads(line)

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
        finally:
            server.shutdown()
            thread.join()
