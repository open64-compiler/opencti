"""Operator-configured Docker engines for managed dTM. No browser-supplied transports."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys
import time

from .backends.docker import DockerWorker, WorkerError
from .dtm_pools import check, name

# These counters are the Linux engine's view. Docker Desktop reports its VM.
PROBE = """
import json, os, time
def topology():
    # Linux exposes the same sibling set for every hardware thread of a core.
    available = os.sched_getaffinity(0)
    groups = set()
    for cpu in available:
        with open("/sys/devices/system/cpu/cpu%d/topology/thread_siblings_list" % cpu) as f:
            siblings = f.read().strip()
            if not siblings:
                raise ValueError("Missing core topology")
            groups.add(siblings)
    return len(available), len(groups)
cpus, cores = topology()
def cpu():
    with open('/proc/stat') as stream:
        return list(map(int, stream.readline().split()[1:9]))
start = cpu()
time.sleep(.20)
end = cpu()
total = sum(end) - sum(start)
with open('/proc/meminfo') as stream:
    mem = {r[0][:-1]:int(r[1]) for r in map(str.split, stream)}
fs = os.statvfs('/')
print(json.dumps(dict(idle=100*(end[3]-start[3])//total,
    memory_mib=mem['MemAvailable']//1024, disk_mib=fs.f_bavail*fs.f_frsize//1048576,
    swap_used=100*(mem['SwapTotal']-mem['SwapFree'])//max(1,mem['SwapTotal']),
    cpus=cpus, cores=cores)))
"""

ARCH = {"linux/arm64": "aarch64", "linux/amd64": "x86_64"}
DEFAULTS = {"min_idle": 0, "min_memory_mib": 128, "min_disk_mib": 64, "max_swap_used": 100}


def thresholds(values):
    check(isinstance(values, dict) and values.keys() <= DEFAULTS.keys(), "Unknown load threshold")
    for field, value in values.items():
        upper = 2**31 if field.endswith("_mib") else 100
        check(type(value) is int and 0 <= value <= upper, "Invalid " + field)
    return {**DEFAULTS, **values}


def pressure(sample, limits):
    if sample["idle"] < limits["min_idle"]:
        return "low CPU idle"
    if sample["memory_mib"] < limits["min_memory_mib"]:
        return "low memory"
    if sample["disk_mib"] < limits["min_disk_mib"]:
        return "low disk"
    if sample["swap_used"] > limits["max_swap_used"]:
        return "high swap"
    return ""


class Engine(DockerWorker):
    """Only dTM can opt in to an SSH engine. Ordinary DockerWorker stays local-only."""

    def __init__(self, image, target=None, limits=None, platform="linux/arm64"):
        super().__init__(image, limits=limits, platform=platform)
        self.target = target
        self.prefix = ["docker"]
        if target is not None:
            check(isinstance(target, dict) and set(target) == {"ssh", "engine"}
                  and isinstance(target["ssh"], str)
                  and re.fullmatch(r"(?:[a-zA-Z0-9][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", target["ssh"])
                  and isinstance(target["engine"], str)
                  and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:-]{15,127}", target["engine"]),
                  "Require an approved SSH alias and pinned Docker engine ID")
            self.prefix += ["--host", "ssh://" + target["ssh"]]

    def cli(self, *args, timeout=8, missing=False, data=None):
        env = None
        if self.target:
            env = {k: v for k, v in os.environ.items()
                   if k not in {"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}}
        try:
            result = subprocess.run([*self.prefix, *args], env=env, input=data, capture_output=True, timeout=timeout,
                                    stdin=subprocess.DEVNULL if data is None else None)
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorkerError("docker_disconnected", "Engine unavailable") from exc
        if result.returncode:
            if missing and (b"No such object:" in result.stderr or b"No such container:" in result.stderr):
                return None
            raise WorkerError("docker_disconnected", "Engine operation not confirmed")
        return result

    def engine_id(self):
        if self.target is None:
            self.require_local()
        engine = self.cli("info", "--format", "{{.ID}}").stdout.decode().strip()
        check(engine and engine != "<no value>" and (self.target is None or engine == self.target["engine"]),
              "Unexpected Docker engine", 503)
        return engine

    def sample(self):
        at = int(time.time())
        engine = self.engine_id()
        check(self.cli("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}").stdout.strip() == self.platform.encode(),
              "Worker platform differs from the native Docker engine")
        meta, = json.loads(self.cli("image", "inspect", self.image).stdout)
        check(meta["Id"] == self.image and meta["Architecture"] == self.platform.split("/")[1] and meta["Os"] == "linux"
              and not (meta.get("Config") or {}).get("Volumes"), "Worker image mismatch")
        result = self.cli("run", "--rm", "--pull=never", "--network", "none", "--read-only",
                          "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit", "16",
                          "--memory", "64m", "--entrypoint", "/usr/bin/python3", self.image, "-I", "-B", "-c", PROBE)
        sample = json.loads(result.stdout)
        check(set(sample) == {"idle", "memory_mib", "disk_mib", "swap_used", "cpus", "cores"}
              and 0 < sample["cores"] <= sample["cpus"]
              and all(type(x) is int and x >= 0 for x in sample.values())
              and max(sample["idle"], sample["swap_used"]) <= 100, "Invalid engine sample")
        if self.target is None and sys.platform == "darwin":
            sample["host_cores"] = int(subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "hw.physicalcpu"], timeout=3))
            check(sample["host_cores"] > 0, "Missing physical core count")
        return {**sample, "at": at, "engine": engine}


class Hosts:
    def __init__(self, worker, config):
        self.image, self.platform = worker.image, worker.platform
        self.targets = config.get("ssh_hosts", {})
        self.local_hosts = config.get("local_hosts", [])
        check(isinstance(self.local_hosts, list) and all(name(h) for h in self.local_hosts),
              "Invalid local host list")
        self.limits = thresholds(config.get("load", {}))
        self.mailbox = config.get("resumable", False)
        check(type(self.mailbox) is bool and isinstance(self.targets, dict), "Invalid managed transport")
        self.engines = {name(host): Engine(self.image, target, platform=self.platform) for host, target in self.targets.items()}
        check(all(e.target for e in self.engines.values()) and
              len({e.target["engine"] for e in self.engines.values()}) == len(self.engines),
              "Configure each remote Docker engine only once")
        self.local = Engine(self.image, platform=self.platform)
        self.samples = {}

    def engine(self, host, limits=None):
        engine = self.engines.get(host, self.local)
        return Engine(engine.image, engine.target, limits, self.platform) if limits else engine

    def probe(self, state):
        if self.targets or self.local_hosts:
            check(not self.targets.keys() & set(self.local_hosts)
                  and self.targets.keys() | set(self.local_hosts) == set(state["profiles"]),
                  "Map every machine exactly once when deploying SSH workers")
        machines = {host: self.engine(host) for host in state["machines"]}
        def measure(engine):
            try:
                return engine.sample()
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                return None
        engines = list(set(machines.values()))
        with ThreadPoolExecutor(max_workers=8) as pool:
            readings = dict(zip(engines, pool.map(measure, engines)))
        self.samples = {}
        for host, engine in machines.items():
            sample = readings[engine]
            if not sample:
                continue
            reason = pressure(sample, self.limits)
            self.samples[host] = {**sample, "reason": reason, "transport": "ssh" if engine.target else "local"}

    def blocked(self, host):
        sample = self.samples.get(host)
        if not sample or sample["at"] + 30 <= time.time():
            return "stale health"
        return sample["reason"]
