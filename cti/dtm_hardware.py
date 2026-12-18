"""Read-only physical hardware inventory for the managed pool administrator."""
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import PurePosixPath
import re
import shlex
import shutil
import subprocess
import time

from .dtm_pools import check, name

GPU_FIELDS = "uuid,name,compute_cap,memory.total,memory.used,utilization.gpu,driver_version"
GPU_COMMAND = ["nvidia-smi", "--query-gpu=" + GPU_FIELDS, "--format=csv,noheader,nounits"]
SSH = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oClearAllForwardings=yes",
       "-oForwardAgent=no", "-oConnectTimeout=5"]
REFRESH_SECONDS = 20


def gpu_rows(text):
    rows = []
    seen = set()
    for row in csv.reader(text.splitlines(), skipinitialspace=True):
        uuid, model, capability, total, used, utilization, driver = [value.strip() for value in row]
        if (not re.fullmatch(r"GPU-[a-fA-F0-9-]+", uuid) or uuid in seen or not model or not driver
                or not re.fullmatch(r"[0-9]+\.[0-9]+", capability)):
            raise ValueError("Invalid GPU identity")
        memory = int(total)
        used_mib = None if used in ("N/A", "[N/A]") else int(used)
        busy = None if utilization in ("N/A", "[N/A]") else int(utilization)
        if memory <= 0 or (used_mib is not None and not 0 <= used_mib <= memory) or (busy is not None and not 0 <= busy <= 100):
            raise ValueError("Invalid GPU telemetry")
        seen.add(uuid)
        rows.append({"uuid": uuid, "model": model, "target": "sm_" + capability.replace(".", ""),
                     "memory_mib": memory, "used_mib": used_mib, "utilization": busy, "driver": driver})
    return rows


def probe(alias, nvcc, nsys=None):
    """Probe only an already provisioned worker. Never accept a browser command."""
    def run(argv):
        command = [*SSH, alias, shlex.join(argv)] if alias else argv
        return subprocess.run(command, capture_output=True, text=True, timeout=8, check=True).stdout

    result = {"at": int(time.time()), "state": "unavailable", "devices": [], "toolkit": None}
    try:
        if not alias and not shutil.which(GPU_COMMAND[0]):
            return result
        result["devices"] = gpu_rows(run(GPU_COMMAND))
        result["state"] = "detected" if result["devices"] else "no_devices"
        if nvcc and result["devices"]:
            try:
                output = run([nvcc, "--version"])
                version = re.search(r"release\s+([0-9.]+),\s+V([0-9.]+)", output)
                if version:
                    result["toolkit"] = version[2]
            except (OSError, subprocess.SubprocessError):
                pass
        if nsys and result["devices"]:
            try:
                result["nsys_version"] = run([nsys, "--version"]).strip()
            except (OSError, subprocess.SubprocessError):
                pass
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, csv.Error):
        pass
    return result


class HardwareInventory:
    """Group execution profiles by verified identity or an operator's host map."""
    def __init__(self, config, profiles, direct):
        self.targets = config.get("linux_hosts" if direct else "ssh_hosts", {})
        self.hosts = config.get("physical_hosts", {})
        check(isinstance(self.hosts, dict), "Physical hosts must be a mapping")
        self.members = {}
        for label, spec in self.hosts.items():
            name(label)
            check(isinstance(spec, dict) and {"profiles"} <= set(spec) <= {"profiles", "nvcc", "nsys"},
                  "Physical host requires profiles and optional nvcc and nsys paths")
            members = spec["profiles"]
            check(isinstance(members, list) and members, "Physical host requires at least one profile")
            for profile in members:
                check(isinstance(profile, str) and profile in profiles and profile not in self.members,
                      "Each physical host profile must be registered exactly once")
                self.members[profile] = label
            for tool in ("nvcc", "nsys"):
                if tool in spec:
                    path = spec[tool]
                    check(isinstance(path, str) and re.fullmatch(r"/[a-zA-Z0-9._/-]+/" + tool, path)
                          and ".." not in PurePosixPath(path).parts, "Use an absolute " + tool + " path")
        check(not self.hosts or set(self.members) == set(profiles), "Map every configured worker profile")
        if self.hosts:
            owners = {}
            for profile, label in self.members.items():
                target = self.targets.get(profile, {})
                identity = target.get("host_id") or target.get("engine")
                for key in (identity, target.get("ssh")):
                    if key:
                        check(owners.setdefault(key, label) == label, "Group profiles for the same physical host")
        self.direct = direct
        self.executor = ThreadPoolExecutor(max_workers=4)
        self.pending = {}
        self.samples = {}

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def gpu(self, alias, nvcc, verified=True, nsys=None):
        key = (alias, nvcc, nsys)
        future = self.pending.get(key)
        if future is not None and future.done():
            sample = future.result()
            if sample["state"] == "unavailable" and key in self.samples:
                previous = self.samples[key]
                if previous.get("devices"):
                    sample.update(devices=previous["devices"], toolkit=previous["toolkit"],
                                  observed_at=previous.get("observed_at", previous["at"]))
            self.samples[key] = sample
            del self.pending[key]
        sample = self.samples.get(key, {"at": 0, "state": "pending", "devices": [], "toolkit": None})
        if not verified:
            return {**sample, "state": "unavailable", "observed_at": sample.get("observed_at", sample["at"])}
        if key not in self.pending and time.time() - sample["at"] >= REFRESH_SECONDS:
            self.pending[key] = self.executor.submit(probe, alias, nvcc, nsys)
        return sample

    def snapshot(self, inventory, readings):
        groups = {}
        for profile in inventory["profiles"]:
            target = self.targets.get(profile, {})
            sample = readings.get(profile, {})
            verified = sample.get("at", 0) + 30 > time.time()
            identity = sample.get("engine") or target.get("host_id") or target.get("engine")
            alias = target.get("ssh")
            label = self.members.get(profile)
            key = label or identity or alias or "local"
            row = groups.setdefault(key, {"label": label or alias or "Local host", "profiles": [],
                                         "identities": [], "alias": alias, "verified": verified,
                                         "nvcc": self.hosts.get(label, {}).get("nvcc"),
                                         "nsys": self.hosts.get(label, {}).get("nsys")})
            row["profiles"].append(profile)
            if identity and identity not in row["identities"]:
                row["identities"].append(identity)
            if verified and not row["verified"]:
                row.update(alias=alias, verified=True)
        hosts = []
        for row in groups.values():
            # GPU discovery is independent of CPU worker health and admission.
            hosts.append({"label": row["label"], "profiles": row["profiles"], "identities": row["identities"],
                          "identity_type": "Linux host" if self.direct else "Docker engine",
                          "nvcc": row["nvcc"], "nsys": row["nsys"],
                          "gpu": self.gpu(row["alias"], row["nvcc"], row["verified"], row["nsys"])})
        return hosts
