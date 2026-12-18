"""Private, single-use Docker endpoints for the managed dTM machine pool."""
from collections import defaultdict
import json
from pathlib import Path
import select
import subprocess
import time
from uuid import uuid4

from .backends.docker import DockerWorker, STORE_LABEL, WorkerError
from .dtm_pools import check
from .native_harness import WORKER_SOURCE
from .store import sha256

SOURCE = Path(__file__).with_name("dtm_endpoint.py")


class Endpoint:
    """A live, inspected container. Its only job transport is a pair of pipes."""

    def __init__(self, worker, machine, generation):
        self.machine = machine
        self.worker = worker
        self.generation = generation
        self.owner = uuid4().hex
        self.name = "opencti-dtm-unit-" + self.owner
        self.engine = worker.engine_id()
        self.program = sha256(WORKER_SOURCE.read_bytes())
        self.endpoint = sha256(SOURCE.read_bytes())
        args = worker.options(self.name, self.owner, capture_core=bool(worker.limits.get("core_mib")))
        self.process = subprocess.Popen([
            "docker", "run", "--rm", "-i", "--init", "--hostname", machine, *args,
            "--label", f"{STORE_LABEL}={generation}", "--log-driver", "none",
            "--entrypoint", "/usr/bin/python3", worker.image, "-I", "-B", "-u", "-c",
            SOURCE.read_text(), WORKER_SOURCE.read_text()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        try:
            check(select.select([self.process.stdout], [], [], 12)[0], "Worker startup timed out", 503)
            hello = json.loads(self.process.stdout.readline(4096))
            check(hello["kind"] == "ready" and hello["host"] == machine and hello["arch"] == "aarch64",
                  "Incompatible Docker worker", 503)
            self.pid = hello["pid"]
            found = worker.inspect(self.name, self.owner, generation)
            check(found and found.state == "running", "Missing Docker worker", 503)
            self.id = found.id
        except Exception:
            self.close()
            raise

    def running(self):
        if self.process.poll() is not None:
            return False
        container = self.worker.inspect(self.name, self.owner, self.generation, self.id)
        return container is not None and container.state == "running"

    def cancel(self):
        if self.running():
            try:
                self.worker.cli("exec", self.id, "/usr/bin/touch", "/tmp/dtm-cancel")
            except WorkerError:
                # Completion can race the cancellation marker.
                if self.running():
                    raise

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            if not DockerWorker.cancel(self.name, self.owner):
                raise OSError("Could not verify removal of the owned Docker worker")
            self.process.wait(timeout=8)
        finally:
            self.process.stdout.close()
        if hasattr(self, "id"):
            found = self.worker.inspect(self.name, self.owner, self.generation, self.id)
            if found is not None and found.state not in ("dead", "exited"):
                check(DockerWorker.cancel(self.name, self.owner), "Unconfirmed worker stop", 503)


class Fleet:
    """Pre-provision granted slots. Java selects the machine, never the controller."""

    def __init__(self, worker, generation):
        self.worker, self.generation = worker, generation
        self.idle = defaultdict(list)
        self.active = {}
        self.faults = set()

    @staticmethod
    def capacity(state, host):
        if state["machines"].get(host) != "enabled":
            return 0
        grant = state["grants"].get(host)
        if not grant or 0 < grant["expires"] <= time.time():
            return 0
        return grant["slots"]

    def reconcile(self, state):
        for host in set(self.idle) | set(state["machines"]):
            size = self.capacity(state, host)
            count = sum(e.machine == host for e in self.active.values())
            waiting = self.idle[host]
            try:
                for endpoint in list(waiting):
                    if not endpoint.running():
                        endpoint.close()
                        waiting.remove(endpoint)
                # Retain already prepared endpoints during a drain until all
                # START events issued under the previous revision are read.
                while len(waiting) + count < size:
                    waiting.append(Endpoint(self.worker, host, self.generation))
                self.faults.discard(host)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.faults.add(host)

    def trim(self, state):
        for host, waiting in self.idle.items():
            target = self.capacity(state, host)
            while len(waiting) > target:
                waiting.pop().close()

    def bind(self, key, host, worker):
        waiting = self.idle[host]
        check(waiting, "No live container on assigned machine", 503)
        endpoint = waiting.pop(0)
        if worker.limits != endpoint.worker.limits:
            endpoint.close()
            endpoint = Endpoint(worker, host, self.generation)
        self.active[key] = endpoint
        check(endpoint.running(), "Worker disappeared before dispatch", 503)
        return endpoint

    def release(self, key):
        endpoint = self.active.get(key)
        if endpoint:
            endpoint.close()
            del self.active[key]

    def close(self):
        for key in list(self.active):
            self.release(key)
        self.trim({"machines": {}})
