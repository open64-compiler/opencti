"""Operator-configured Docker engines for managed dTM. No browser-supplied transports."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .adapters.native_regression import Options
from .backends.docker import DockerWorker, IMAGE_ID, WorkerError
from .dtm_pools import check, name
from .worker_profiles import LINUX_ARCH as ARCH

# These counters are the Linux engine's view. Docker Desktop reports its VM.
PROBE = Path(__file__).with_name("dtm_probe.py").read_text()

DEFAULTS = {"min_idle": 0, "min_memory_mib": 128, "min_disk_mib": 64, "max_swap_used": 100}


def execution_backend(config, system):
    mode = config.get("backend", "auto")
    check(mode in ("auto", "docker", "linux"), "Choose auto, docker or linux")
    if mode == "auto":
        # Only a provisioned, trusted Linux site can opt into process execution.
        mode = "linux" if system == "linux" and config.get("linux_hosts") else "docker"
    if mode == "linux" and system != "linux":
        check(isinstance(config.get("linux_hosts"), dict) and config["linux_hosts"] and all(isinstance(h, dict) and h.get("ssh")
              for h in config["linux_hosts"].values()), "Local macOS execution requires Docker")
    return mode


def execution_arch(plan):
    """These managed units build and run natively. Never infer a target from spare capacity."""
    arch = ARCH[plan["platform"]]
    check(plan.get("regression_worker", {}).get("platform", plan["platform"]) == plan["platform"],
          "Conflicting registered worker architecture")
    check(not plan.get("compile_profile"), "Cross-build profiles need a separate compile-only provider")
    for test in plan["tests"]:
        options = Options(test)
        check(options.value("CTI_TARGET_OS", "Linux") == "Linux"
              and options.value("CTI_TARGET_ARCH", arch) == arch, "Plan target differs from worker architecture")
        flags = options.flags() + options.tokens("LD_OPTIONS")
        for frontend in {source["frontend"] for source in test.get("sources", [])} | {"CC"}:
            flags.extend(options.tokens(frontend + "_OPTIONS"))
        for index, flag in enumerate(flags):
            if flag in ("--target", "-target"):
                target = flags[index + 1] if index + 1 < len(flags) else ""
            elif flag.startswith(("--target=", "-target=")):
                target = flag.partition("=")[2]
            else:
                check(flag not in ("-m32", "-mx32", "-m16") and not flag.startswith("-mabi=ilp32"),
                      "Unsupported 32-bit target for a native 64-bit worker")
                continue
            check(target.split("-")[0] == arch, "Compiler target differs from worker architecture")
    return arch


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
        self.plan_image = image
        super().__init__(image, limits=limits, platform=platform)
        self.target = target
        self.prefix = ["docker"]
        if target is not None:
            check(isinstance(target, dict) and {"ssh", "engine"} <= set(target) <= {"ssh", "engine", "image"}
                  and isinstance(target["ssh"], str)
                  and re.fullmatch(r"(?:[a-zA-Z0-9][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", target["ssh"])
                  and isinstance(target["engine"], str)
                  and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:-]{15,127}", target["engine"]),
                  "Require an approved SSH alias and pinned Docker engine ID")
            remote_image = target.get("image", image)
            check(isinstance(remote_image, str) and IMAGE_ID.fullmatch(remote_image),
                  "Require a pinned remote Docker image ID")
            self.image = remote_image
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

    def image_metadata(self):
        meta, = json.loads(self.cli("image", "inspect", self.image).stdout)
        check(meta["Id"] == self.image and meta["Architecture"] == self.platform.split("/")[1] and meta["Os"] == "linux"
              and not (meta.get("Config") or {}).get("Volumes"), "Worker image mismatch")
        return meta

    def verify_image(self):
        metadata = self.image_metadata()
        if self.image != self.plan_image:
            # Engine image IDs may identify a manifest or its config. The
            # operator pins both IDs, and the runtime config and ordered
            # uncompressed layer digests must match across the trusted engines.
            local = Engine(self.plan_image, platform=self.platform)
            local.require_local()
            expected = local.image_metadata()
            rootfs = metadata.get("RootFS", {})
            layers = rootfs.get("Layers")
            check(isinstance(metadata.get("Config"), dict) and metadata["Config"] == expected.get("Config")
                  and rootfs == expected.get("RootFS") and rootfs.get("Type") == "layers"
                  and isinstance(layers, list) and layers
                  and all(isinstance(layer, str) and IMAGE_ID.fullmatch(layer) for layer in layers),
                  "Remote worker differs from the pinned plan image")

    def sample(self):
        at = int(time.time())
        engine = self.engine_id()
        check(self.cli("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}").stdout.strip() == self.platform.encode(),
              "Worker platform differs from the native Docker engine")
        self.verify_image()
        result = self.cli("run", "--rm", "--pull=never", "--network", "none", "--read-only",
                          "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit", "16",
                          "--memory", "128m", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=8m", "--entrypoint", "/usr/bin/python3", self.image, "-I", "-B", "-c", PROBE)
        sample = json.loads(result.stdout)
        check(sample.pop("compiler_arch", None) == ARCH[self.platform], "GCC output architecture mismatch")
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
        return Engine(self.image, engine.target, limits, self.platform) if limits else engine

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
