"""Installed Linux dTM worker. Run with /usr/bin/python3 -I -B -u and a dedicated uid."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import resource
import signal
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def version():
    files = ("dtm_process.py", "dtm_probe.py", "dtm_endpoint.py", "phase_worker.py")
    return digest(b"".join((HERE / name).read_bytes() for name in files))


def machine():
    # Minimal Linux installations can lack a permanent machine ID.
    source = Path("/etc/machine-id")
    value = source.read_text().strip() if source.exists() else ""
    if not value or value == "uninitialized":
        value = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return digest(value.encode())


def identity():
    arch = {"x86_64": "amd64", "aarch64": "arm64", "riscv64": "riscv64"}[platform.machine()]
    compiler = "/usr/bin/gcc"
    for path in (compiler, "/usr/bin/tar", "/bin/bash", "/usr/bin/cmp", "/usr/bin/diff"):
        if not os.access(path, os.X_OK):
            raise ValueError("Missing " + path)
    target = subprocess.check_output([compiler, "-dumpmachine"], timeout=4).decode().strip()
    if target.split("-")[0] != platform.machine():
        raise ValueError("Use a native GCC toolchain")
    profile = [arch, target, digest(Path(compiler).read_bytes()), platform.libc_ver()]
    for tool in ("cc1", "as", "ld"):
        path = subprocess.check_output([compiler, "-print-prog-name=" + tool], timeout=4).decode().strip()
        profile.append(digest((Path("/usr/bin") / path).read_bytes()))
    return dict(host_id=machine(), toolchain=digest(json.dumps(profile).encode()),
                platform="linux/" + arch, version=version())


def interrupt(*_):
    raise TimeoutError("Direct unit interrupted")


def main():
    if sys.platform != "linux" or os.geteuid() == 0:
        raise ValueError("Direct dTM requires an unprivileged Linux account")
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LANG="C", LC_ALL="C")
    sys.path.insert(0, str(HERE))
    import dtm_probe
    action, = sys.argv[1:]
    if action == "probe":
        sample = dtm_probe.sample("/tmp")
        if sample["compiler_arch"] != platform.machine():
            raise ValueError("GCC emits objects for a different architecture")
        print(json.dumps({**identity(), **sample}))
        return
    request = json.loads(sys.stdin.buffer.readline(65536))
    owner = request["owner"]
    if not re.fullmatch("[0-9a-f]{32}", owner) or request["host_id"] != machine():
        raise ValueError("Wrong worker allocation")
    root = Path("/tmp") / ("opencti-dtm-" + owner)
    if action in ("cancel", "status"):
        try:
            metadata = root.lstat()
        except FileNotFoundError:
            print("stopped")
            return
        if root.is_symlink() or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
            raise ValueError("Unexpected worker directory")
        with (root / "lock").open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if action == "cancel":
                    (root / "cancel").touch()
                print("running")
                return
        # An unclean exit may leave descendants. Never infer a safe retry.
        raise ValueError("Inspect abandoned direct worker " + owner)
    if action != "start" or request["identity"] != identity():
        raise ValueError("Unexpected direct worker or toolchain")
    for tool in request["tools"]:
        if not Path(tool).is_absolute() or not Path(tool).is_file() or not os.access(tool, os.X_OK):
            raise ValueError("Missing registered tool")
    import dtm_endpoint as endpoint
    import phase_worker as phase
    import shutil
    root.mkdir(mode=0o700)
    try:
        with (root / "lock").open("xb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.chdir(root)
            os.environ.update(HOME=str(root), TMPDIR=str(root))
            tempfile.tempdir = str(root)
            limits = request["limits"]
            for kind, value in ((resource.RLIMIT_CORE, 0),
                                (resource.RLIMIT_FSIZE, limits.get("file_mib", 8) << 20),
                                (resource.RLIMIT_AS, limits["memory_mib"] << 20)):
                _, hard = resource.getrlimit(kind)
                limit = value if hard == resource.RLIM_INFINITY else min(value, hard)
                resource.setrlimit(kind, (limit, limit))
            for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
                signal.signal(sig, interrupt)
            endpoint.ROOT = root / "case"
            endpoint.INPUT = endpoint.ROOT / "input"
            endpoint.CANCEL = root / "cancel"
            signal.alarm(60)
            endpoint.serve(phase, request["machine"], process=owner)
    finally:
        signal.alarm(0)
        os.chdir("/")
        shutil.rmtree(root)


if __name__ == "__main__":
    main()
