"""Bounded, pinned profiles for native build workers and application resources."""
from dataclasses import dataclass
import json
from pathlib import PurePosixPath
import re

from .backends.docker import DockerWorker, LIMITS, PLATFORM

PLATFORMS = {PLATFORM, "linux/arm64"}
LINUX_ARCH = {"linux/amd64": "x86_64", "linux/arm64": "aarch64", "linux/riscv64": "riscv64"}
MAX_CAPTURE_MIB = 256
MAX_FILE_MIB = 512
RISCV_ABIS = {"lp64", "lp64f", "lp64d"}
RESOURCES = {
    "cpus": (1, 8), "memory_mib": (128, 8192), "pids": (32, 1024),
    "timeout_seconds": (5, 1800), "tmpfs_mib": (32, 4096), "file_mib": (8, 128),
    "phase_timeout_seconds": (1, 900),
}


def load_profile(path, kind):
    with path.open("rb") as stream:
        data = stream.read(16385)
    if len(data) > 16384:
        raise ValueError("Worker profile exceeds 16 KiB")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Worker profile must be an object")
    if kind == "resources":
        return resources(value)
    return cross_build(value)


def resource_ranges(*, expanded=False):
    return {**RESOURCES, "file_mib": (8, MAX_FILE_MIB if expanded else 128),
            "capture_mib": (2, MAX_CAPTURE_MIB if expanded else 32)}


def resources(value, *, expanded=False):
    ranges = resource_ranges(expanded=expanded)
    platform = value.get("platform", PLATFORM)
    values = {"capture_mib": 8, **{key: item for key, item in value.items() if key != "platform"}}
    if (values.keys() != ranges.keys() or not isinstance(platform, str) or platform not in PLATFORMS
            or any(type(values[key]) is not int or not low <= values[key] <= high
                   for key, (low, high) in ranges.items())
            or values["phase_timeout_seconds"] >= values["timeout_seconds"]):
        raise ValueError("Invalid resource profile or phase timeout exceeds the worker deadline")
    return value


def cross_build(value):
    if (set(value) != {"name", "platform", "compiler", "sysroot", "march", "abi"}
            or not all(isinstance(item, str) for item in value.values())
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", value["name"])
            or value["platform"] not in PLATFORMS or value["abi"] not in RISCV_ABIS
            or not re.fullmatch(r"rv64[a-z0-9_]{1,100}", value["march"])):
        raise ValueError("Invalid approved RISC-V compile-only profile")
    for key in ("compiler", "sysroot"):
        path = value[key]
        if (not re.fullmatch(r"/[A-Za-z0-9_./+-]+", path) or str(PurePosixPath(path)) != path
                or ".." in PurePosixPath(path).parts):
            raise ValueError(f"Compile-only {key} must be a canonical image path")
    return value


def build_preflight(worker, profile, owner):
    worker.verify_runtime()
    # Trusted paths came from the pinned profile and are passed as arguments.
    for argv, prefix in (
        (["/bin/sh", "-ec", 'test -x /usr/bin/python3 && command -v tar >/dev/null && test -d "$1"',
          "opencti-build", profile["sysroot"]], b""),
        ([profile["compiler"], "-dumpmachine"], b"riscv64"),
        ([profile["compiler"], "-Q", "--help=target", "-march=" + profile["march"],
          "-mabi=" + profile["abi"], "--sysroot=" + profile["sysroot"]], b""),
    ):
        code, data, state = worker.run(owner, "cross-build", argv, [], timeout=10)
        if code or state != "exited" or not data.strip().startswith(prefix):
            raise ValueError("The pinned build worker failed the RISC-V compiler or sysroot check")


def application_preflight(worker, owner):
    worker.verify_runtime()
    argv = ["/bin/sh", "-ec",
            "test -x /usr/bin/python3 && test -x /bin/bash && command -v tar >/dev/null && /usr/bin/make --version"]
    code, data, state = worker.run(owner, "application-profile", argv, [], timeout=10)
    if code or state != "exited" or not data.startswith(b"GNU Make"):
        raise ValueError("The pinned application worker needs Python, Bash, tar and GNU Make")


def regression_preflight(worker, profile, owner, tools=()):
    worker.verify_runtime()
    for argv in (
        ["/bin/sh", "-ec", "test -x /usr/bin/python3 && test -x /bin/bash && "
         "test -x /usr/bin/diff && test -x /usr/bin/cmp && command -v tar >/dev/null"],
        [profile["compiler"], "--version"],
    ):
        code, _, state = worker.run(owner, "regression-profile", argv, [], timeout=10)
        if code or state != "exited":
            raise ValueError("The pinned regression worker needs Python, Bash, tar, diff, cmp and its declared C compiler")
    if tools:
        code, output, state = worker.run(
            owner, "regression-tools",
            ["/bin/sh", "-ec", 'for path do test -f "$path" && test -x "$path" || { printf "%s\n" "$path"; exit 1; }; done',
             "opencti-tools", *tools], [], timeout=10)
        if code or state != "exited":
            missing = output.decode(errors="replace").strip()
            raise ValueError("Required registered regression tool is unavailable" + (f": {missing}" if missing else ""))


def native_compiler_path(path):
    return (isinstance(path, str) and re.fullmatch(r"/[A-Za-z0-9_./+-]+", path)
            and str(PurePosixPath(path)) == path and ".." not in PurePosixPath(path).parts)


@dataclass(frozen=True)
class LinuxProfile:
    toolchain: str
    platform: str
    limits: dict
    tools: tuple = ()
    compiler: str = "/usr/bin/gcc"
    image = None

    def __post_init__(self):
        if (self.platform not in LINUX_ARCH or not isinstance(self.toolchain, str)
                or not re.fullmatch(r"[0-9a-f]{64}", self.toolchain)
                or not native_compiler_path(self.compiler)):
            raise ValueError("Use the Linux worker probe's platform and toolchain fingerprint")


def worker_for(plan, factory=DockerWorker):
    options = {}
    if "resources" in plan:
        options["limits"] = resources(plan["resources"], expanded=True)
        options["platform"] = plan["resources"].get("platform", PLATFORM)
    if "compile_profile" in plan:
        options["platform"] = cross_build(plan["compile_profile"])["platform"]
    if "regression_worker" in plan:
        profile = plan["regression_worker"]
        options["platform"] = profile["platform"]
        if profile.get("core_mib"):
            options["limits"] = {**options.get("limits", LIMITS), "core_mib": profile["core_mib"]}
    if "linux_toolchain" in plan:
        if plan["image_id"] is not None or "compile_profile" in plan:
            raise ValueError("Incompatible direct Linux profile")
        compiler = (plan.get("linux_compiler", "/usr/bin/gcc") if plan.get("linux_wrapper")
                    else plan["regression_worker"]["compiler"])
        return LinuxProfile(plan["linux_toolchain"], options["platform"], options.get("limits", LIMITS),
                            tuple(plan.get("linux_tools", ())), compiler)
    return factory(plan["image_id"], **options)
