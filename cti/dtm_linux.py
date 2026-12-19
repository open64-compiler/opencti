"""Trusted Linux processes on local or SSH hosts. No Docker daemon or shared mount."""
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import re
import select
import subprocess
import time
from uuid import uuid4

from .dtm_containers import Fleet, SOURCE, WORKER_SOURCE
from .backends.docker import WorkerError
from .dtm_mailbox import Mailbox
from .dtm_hosts import ARCH, Hosts, thresholds
from .dtm_pools import check, name
from .dtm_process import version
from .store import canonical, sha256
from .worker_profiles import native_compiler_path


class LinuxHost:
    def __init__(self, profile, config):
        check(isinstance(config, dict) and set(config) - {"compiler"} in ({"host_id"}, {"host_id", "ssh", "script"})
              and isinstance(config.get("host_id"), str) and re.fullmatch("[0-9a-f]{64}", config["host_id"]),
              "Specify a pinned Linux host ID and optional SSH alias and installed script")
        self.config = config
        compiler = config.get("compiler")
        self.compiler_args = []
        if compiler is not None:
            check(isinstance(compiler, dict) and set(compiler) == {"path", "root", "toolchain"}
                  and native_compiler_path(compiler["path"]) and native_compiler_path(compiler["root"])
                  and Path(compiler["path"]).is_relative_to(compiler["root"])
                  and compiler["root"] != "/", "Configure a compiler path, installation root and fingerprint")
            profile = replace(profile, compiler=compiler["path"], toolchain=compiler["toolchain"])
            self.compiler_args = [compiler["path"], compiler["root"]]
        self.compiler = profile.compiler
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
        if self.compiler_args:
            self.expected["compiler"] = self.compiler

    def matches(self, profile):
        return (profile.platform == self.expected["platform"]
                and profile.toolchain == self.expected["toolchain"] and profile.compiler == self.compiler)

    def call(self, action, owner=None, *, payload=b"", **fields):
        data = canonical(dict(owner=owner, host_id=self.expected["host_id"], **fields)) + b"\n" + payload
        return subprocess.run([*self.command, action, *self.compiler_args], input=data, check=True, timeout=30,
                              capture_output=True).stdout

    def sample(self):
        now = int(time.time())
        sample = json.loads(self.call("probe"))
        check(all(sample.pop(k) == v for k, v in self.expected.items()), "Linux worker fingerprint mismatch")
        check(sample.pop("compiler_arch", None) == ARCH[self.expected["platform"]], "Wrong compiler output architecture")
        check(set(sample) == {"idle", "memory_mib", "disk_mib", "swap_used", "cpus", "cores"}
              and all(type(v) is int and v >= 0 for v in sample.values())
              and 0 < sample["cores"] <= sample["cpus"] and max(sample["idle"], sample["swap_used"]) <= 100,
              "Invalid Linux worker load")
        return {**sample, "at": now, "engine": self.expected["host_id"]}

    def stopped(self, owner):
        return self.call("status", owner).strip() == b"stopped"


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
        previous = self.samples
        super().probe(state)
        # A compiler-specific probe can fail while another profile on the same
        # physical host remains healthy. Preserve its capacity identity, without
        # admitting new work through the unavailable compiler profile.
        for host in state["machines"]:
            if host not in self.samples:
                host_id = self.engines[host].expected["host_id"]
                sample = previous.get(host) or next((s for s in self.samples.values()
                                                     if s["engine"] == host_id), None)
                if sample:
                    self.samples[host] = {**sample, "at": 0, "reason": "stale health"}

    def engine(self, host):
        return self.engines[host]


class LinuxMailbox(Mailbox):
    def validate(self, bound):
        check(self.identifier == bound["process"] == bound["owner"] and self.engine.expected["host_id"] == bound["engine"]
              and self.engine.expected["toolchain"] == bound["linux_toolchain"] and bound.get("offline_seconds"),
              "Wrong detached Linux worker")

    def exchange(self, reconnect):
        check(self.seq == 1, "Expected one complete Linux unit")
        try:
            if self.cancelled and self.cancelled():
                self.engine.call("cancel", self.identifier)
                self.cancelled = None
            return self.engine.call("exchange", self.identifier, offset=self.offset, digest=self.digest,
                                    payload=self.pending)
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorkerError("linux_disconnected", "Detached worker unavailable") from exc


class Process:

    def __init__(self, host, machine, profile, mailbox=False):
        check(host.matches(profile),
              "Java selected an incompatible Linux host")
        self.host, self.machine = host, machine
        self.engine = host.expected["host_id"]
        self.id = self.owner = uuid4().hex
        self.program = sha256(WORKER_SOURCE.read_bytes())
        self.endpoint = sha256(SOURCE.read_bytes())
        self.mailbox = mailbox
        if mailbox:
            self.process = None
            raw = host.call("detach", self.owner, identity=host.expected, machine=machine,
                            limits=profile.limits, tools=profile.tools)
            hello = json.loads(raw)
            check(hello["kind"] == "ready" and hello["host"] == machine and hello["process"] == self.id,
                  "Wrong detached worker assignment")
            self.pid = hello["pid"]
            return
        self.process = subprocess.Popen([*host.command, "start", *host.compiler_args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0)
        try:
            request = dict(identity=host.expected, owner=self.owner, machine=machine,
                           host_id=self.engine, limits=profile.limits, tools=profile.tools)
            self.process.stdin.write(canonical(request) + b"\n")
            check(select.select([self.process.stdout], [], [], 45)[0], "Linux worker startup timed out")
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
        if self.mailbox or self.process.poll() is None:
            try:
                self.host.call("cancel", self.owner)
            except (OSError, subprocess.SubprocessError) as exc:
                if self.mailbox:
                    raise WorkerError("linux_disconnected", "Cancellation awaiting reconnect") from exc
                raise

    def close(self):
        if self.mailbox:
            release(self.host, self.owner)
            return
        self.process.stdin.close()
        try:
            status = self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.cancel()
            status = self.process.wait(timeout=10)
        self.process.stdout.close()
        if status != 0:
            check(self.host.stopped(self.owner), "Waiting for Linux worker stop confirmation", 503)


def release(host, owner):
    if host.call("release", owner).strip() == b"stopped":
        return
    for _ in range(10):
        time.sleep(.1)
        if host.stopped(owner):
            return
    raise ValueError("Waiting for detached Linux worker stop confirmation")


class LinuxFleet(Fleet):
    def __init__(self, worker, generation, config):
        self.hosts = LinuxHosts(worker, config)
        self.hosts.mailbox = False
        self.worker, self.generation = worker, generation
        self.idle = defaultdict(list)
        self.active = {}
        self.faults = set()

    def capacity(self, state, host):
        # Processes start only after Java grants an assignment.
        return 0

    def bind(self, key, host, worker):
        endpoint = Process(self.hosts.engine(host), host, worker, self.hosts.mailbox)
        self.active[key] = endpoint
        return endpoint
