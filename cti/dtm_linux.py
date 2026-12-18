"""Trusted Linux processes on local or SSH hosts. No Docker daemon or shared mount."""
from collections import defaultdict
import json
from pathlib import Path
import re
import select
import subprocess
import time
from uuid import uuid4

from .dtm_containers import Fleet, SOURCE, WORKER_SOURCE
from .dtm_hosts import ARCH, Hosts, thresholds
from .dtm_pools import check, name
from .dtm_process import version
from .store import canonical, sha256


class LinuxHost:
    def __init__(self, profile, config):
        check(isinstance(config, dict) and set(config) in ({"host_id"}, {"host_id", "ssh", "script"})
              and isinstance(config.get("host_id"), str) and re.fullmatch("[0-9a-f]{64}", config["host_id"]),
              "Specify a pinned Linux host ID and optional SSH alias and installed script")
        self.target = config.get("ssh")
        self.command = []
        script = str(Path(__file__).with_name("dtm_process.py"))
        if "ssh" in config:
            script = config["script"]
            check(isinstance(self.target, str) and re.fullmatch(r"(?:[\w][\w.-]*@)?[\w][\w.-]*", self.target, re.ASCII)
                  and isinstance(script, str) and re.fullmatch(r"/[a-zA-Z0-9._/-]+/dtm_process\.py", script)
                  and ".." not in Path(script).parts, "Use a trusted SSH alias and absolute worker script")
            self.command = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                            "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oConnectTimeout=5", self.target]
        self.command += ["/usr/bin/python3", "-I", "-B", "-u", script]
        self.expected = dict(host_id=config["host_id"], toolchain=profile.toolchain,
                             platform=profile.platform, version=version())

    def call(self, action, owner=None):
        data = canonical(dict(owner=owner, host_id=self.expected["host_id"])) + b"\n"
        return subprocess.run([*self.command, action], input=data, check=True, timeout=12,
                              capture_output=True).stdout.strip()

    def sample(self):
        now = int(time.time())
        sample = json.loads(self.call("probe"))
        check(all(sample.pop(k) == v for k, v in self.expected.items()), "Linux worker fingerprint mismatch")
        check(sample.pop("compiler_arch", None) == ARCH[self.expected["platform"]], "Wrong GCC output architecture")
        check(set(sample) == {"idle", "memory_mib", "disk_mib", "swap_used", "cpus", "cores"}
              and all(type(v) is int and v >= 0 for v in sample.values())
              and 0 < sample["cores"] <= sample["cpus"] and max(sample["idle"], sample["swap_used"]) <= 100,
              "Invalid Linux worker load")
        return {**sample, "at": now, "engine": self.expected["host_id"]}

    def stopped(self, owner):
        return self.call("status", owner) == b"stopped"


class LinuxHosts(Hosts):
    def __init__(self, profile, config):
        self.targets = config["linux_hosts"]
        check(isinstance(self.targets, dict) and self.targets, "Configure the Linux worker hosts")
        self.profiles = {ARCH[p]: v for p, v in profile.items()}
        self.engines = {}
        self.local_hosts = []
        self.samples = {}
        self.limits = thresholds(config.get("load", {}))

    def probe(self, state):
        check(self.targets.keys() == state["profiles"].keys(), "Map every Linux host exactly once")
        if not self.engines:
            self.engines = {name(h): LinuxHost(self.profiles[state["architectures"][h]], spec)
                            for h, spec in self.targets.items()}
        super().probe(state)

    def engine(self, host):
        return self.engines[host]


class Process:
    mailbox = False

    def __init__(self, host, machine, profile):
        check(profile.platform == host.expected["platform"] and profile.toolchain == host.expected["toolchain"],
              "Java selected an incompatible Linux host")
        self.host, self.machine = host, machine
        self.engine = host.expected["host_id"]
        self.id = self.owner = uuid4().hex
        self.program = sha256(WORKER_SOURCE.read_bytes())
        self.endpoint = sha256(SOURCE.read_bytes())
        self.process = subprocess.Popen([*host.command, "start"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0)
        try:
            request = dict(identity=host.expected, owner=self.owner, machine=machine,
                           host_id=self.engine, limits=profile.limits, tools=profile.tools)
            self.process.stdin.write(canonical(request) + b"\n")
            check(select.select([self.process.stdout], [], [], 15)[0], "Linux worker startup timed out")
            hello = json.loads(self.process.stdout.readline(4096))
            check(hello["kind"] == "ready" and hello["host"] == machine and hello["process"] == self.id,
                  "Wrong direct worker assignment")
            self.pid = hello["pid"]
        except Exception:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            raise

    def cancel(self):
        if self.process.poll() is None:
            self.host.call("cancel", self.owner)

    def close(self):
        self.process.stdin.close()
        try:
            status = self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.cancel()
            status = self.process.wait(timeout=10)
        self.process.stdout.close()
        if status != 0:
            check(self.host.stopped(self.owner), "Waiting for Linux worker stop confirmation", 503)


class LinuxFleet(Fleet):
    def __init__(self, worker, generation, config):
        self.hosts = LinuxHosts(worker, config)
        self.worker, self.generation = worker, generation
        self.idle = defaultdict(list)
        self.active = {}
        self.faults = set()

    def capacity(self, state, host):
        # Processes start only after Java grants an assignment.
        return 0

    def bind(self, key, host, worker):
        endpoint = Process(self.hosts.engine(host), host, worker)
        self.active[key] = endpoint
        return endpoint
