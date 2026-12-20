"""Run the Classic queue beside pause.py. Mount only a disposable authority directory writable."""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from java import ROOT, stage


def inside():
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        config, work = stage(home)
        (home / "dtm/log").mkdir()
        fixtures = Path(__file__).parent
        subprocess.run(["javac", "-d", home, *sorted((ROOT / "dtm/src").glob("*.java")),
                        fixtures / "SharedFixture.java", fixtures / "WorkerDispatch.java"], check=True)
        java = ["java", "-cp", home]
        with subprocess.Popen([*java, "SharedFixture", config], cwd=home, stdin=subprocess.PIPE, text=True) as perf:
            try:
                for line in sys.stdin:
                    if line.strip() == "units":
                        # Hold both Classic workers long enough to observe their common marker.
                        driver = home / "Scripts/drivers/fixture.py"
                        driver.write_text(driver.read_text().replace("import os", "import os, time; time.sleep(2)"))
                        job = subprocess.run([*java, "WorkerDispatch", config, work], cwd=home,
                                             text=True, capture_output=True, timeout=35)
                        assert job.returncode == 0 and job.stdout.count("REPLY FINISH%") == 2, job
                        assert job.stdout.count("Task Completed(0, 0,") == 2, job
                        print("FIXTURE finished", flush=True)
                    else:
                        perf.stdin.write(line)
                        perf.stdin.flush()
            finally:
                perf.stdin.close()


@contextmanager
def classic(root, scheduler):
    directory = root / "authority"
    directory.mkdir(mode=0o700)
    (directory / "hosts").write_text("shared Engine. worker-a worker-b a\n")
    (directory / "hosts.claims").mkdir(mode=0o700)
    command = ["docker", "run", "--rm", "-i", "--pull=never", "--network", "none", "--read-only",
               "--cap-drop=ALL", "--tmpfs", "/tmp:exec,nosuid,nodev,size=192m", "-v", f"{ROOT}:/src:ro",
               "-v", f"{directory}:/fixture", "-e", "DTM_HOST_AUTHORITY_FILE=/fixture/hosts",
               "--entrypoint", "/usr/bin/python3", scheduler, "-B", "/src/validation/dtm-python-worker/shared.py"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as proc:
        def exchange(op, expected):
            if op:
                proc.stdin.write((op + "\n").encode())
            if not expected:
                return
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                assert select.select([proc.stdout], [], [], 45)[0], "Classic timed out"
                line = proc.stdout.readline().decode().strip()
                assert line, "Classic fixture stopped"
                if line.startswith("FIXTURE "):
                    assert line == "FIXTURE " + expected, (op, line)
                    return
            raise AssertionError("Classic fixture timed out")
        try:
            exchange(None, "ready")
            exchange("reserve", "acquired")
            yield exchange
        finally:
            proc.stdin.close()
            proc.wait(timeout=45)
        assert proc.returncode == 0


if __name__ == "__main__":
    assert os.getenv("DTM_HOST_AUTHORITY_FILE") == "/fixture/hosts"
    inside()
