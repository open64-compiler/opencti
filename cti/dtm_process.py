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
import time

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


def file_hash(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            checksum.update(block)
    return checksum.digest()


def compiler_tree(root):
    """Fingerprint the installed driver, compiler phases, headers and runtime libraries."""
    checksum = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root))
        if path.is_symlink():
            link = os.readlink(path)
            checksum.update(json.dumps([relative, "link", link]).encode() + b"\n")
            # An installed link may refer to a system library. Include that file too.
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                if not resolved.is_file():
                    raise ValueError("Compiler links outside its installation must be regular files")
                checksum.update(file_hash(resolved))
        elif path.is_file():
            checksum.update(json.dumps([relative, path.stat().st_mode & 0o777]).encode() + b"\n")
            checksum.update(file_hash(path))
        elif not path.is_dir():
            raise ValueError("Unexpected special file in compiler installation")
    return checksum.hexdigest()


def identity(compiler="/usr/bin/gcc", installation=None):
    arch = {"x86_64": "amd64", "aarch64": "arm64", "riscv64": "riscv64"}[platform.machine()]
    gcc = "/usr/bin/gcc"
    for path in (gcc, compiler, "/usr/bin/tar", "/bin/bash", "/usr/bin/cmp", "/usr/bin/diff"):
        if not os.access(path, os.X_OK):
            raise ValueError("Missing " + path)
    target = subprocess.check_output([gcc, "-dumpmachine"], timeout=4).decode().strip()
    if target.split("-")[0] != platform.machine():
        raise ValueError("Use a native host toolchain")
    # Preserve the existing GCC fingerprint for previously retained plans.
    profile = [arch, target, digest(Path(gcc).read_bytes()), platform.libc_ver()]
    for tool in ("cc1", "as", "ld"):
        path = subprocess.check_output([gcc, "-print-prog-name=" + tool], timeout=4).decode().strip()
        profile.append(digest((Path("/usr/bin") / path).read_bytes()))
    info = dict(host_id=machine(), platform="linux/" + arch, version=version())
    if installation is not None:
        root = Path(installation).resolve(strict=True)
        driver = Path(compiler).resolve(strict=True)
        if root == Path("/") or not root.is_dir() or not driver.is_relative_to(root):
            raise ValueError("Compiler must belong to its registered installation")
        profile.extend([compiler, str(root), compiler_tree(root)])
        info["compiler"] = compiler
    elif compiler != gcc:
        raise ValueError("Register the compiler installation")
    info["toolchain"] = digest(json.dumps(profile).encode())
    return info


def interrupt(*_):
    raise TimeoutError("Direct unit interrupted")


def exchange(root, request):
    """Stage one complete unit atomically. Subsequent reads use the same owner and digest."""
    channel = root / "channel"
    offset, expected = request["offset"], request["digest"]
    if type(offset) is not int or not 0 <= offset < 1000000 or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("Invalid response offset or batch digest")
    target = channel / "1.in"
    data = sys.stdin.buffer.read((16 << 20) + 1)
    if data:
        if len(data) > 16 << 20 or digest(data) != expected:
            raise ValueError("Invalid unit batch")
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=channel) as tmp:
                tmp.write(data)
                tmp.flush()
                try:
                    os.link(tmp.name, target)
                except FileExistsError:
                    pass
    if not target.is_file() or target.is_symlink() or file_hash(target).hex() != expected:
        raise ValueError("Missing or conflicting unit batch")
    until, sent = time.monotonic() + 1, 0
    while sent < 8 << 20:
        frame = channel / f"1.{offset}.out"
        if frame.is_file() and not frame.is_symlink():
            sent += sys.stdout.buffer.write(frame.read_bytes())
            offset += 1
        elif sent or time.monotonic() >= until:
            break
        else:
            time.sleep(.025)


def detached(root, endpoint):
    # SSH only owns the bootstrap process. The child holds the worker lock
    # and keeps its private directory until acknowledgement or expiry.
    endpoint.CHANNEL = root / "channel"
    pid = os.fork()
    if pid:
        hello = endpoint.CHANNEL / "0.0.out"
        until = time.monotonic() + 10
        while not hello.exists():
            if time.monotonic() > until or os.waitpid(pid, os.WNOHANG)[0]:
                raise ValueError("Detached worker did not become ready")
            time.sleep(.025)
        sys.stdout.buffer.write(hello.read_bytes())
        return False
    os.setsid()
    with open(os.devnull, "r+b") as null:
        for fd in (0, 1, 2):
            os.dup2(null.fileno(), fd)
    return True


def main():
    if sys.platform != "linux" or os.geteuid() == 0:
        raise ValueError("Direct dTM requires an unprivileged Linux account")
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LANG="C", LC_ALL="C")
    sys.path.insert(0, str(HERE))
    import dtm_probe
    action, *compiler_args = sys.argv[1:]
    if compiler_args and len(compiler_args) != 2:
        raise ValueError("Expected a compiler path and installation root")
    compiler = compiler_args[0] if compiler_args else "/usr/bin/gcc"
    if action == "probe":
        sample = dtm_probe.sample("/tmp", compiler)
        if sample["compiler_arch"] != platform.machine():
            raise ValueError("Compiler emits objects for a different architecture")
        print(json.dumps({**identity(*compiler_args), **sample}))
        return
    request = json.loads(sys.stdin.buffer.readline(65536))
    owner = request["owner"]
    if not re.fullmatch("[0-9a-f]{32}", owner) or request["host_id"] != machine():
        raise ValueError("Wrong worker allocation")
    root = Path("/tmp") / ("opencti-dtm-" + owner)
    if action in ("cancel", "status", "exchange", "release"):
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
                if action == "exchange":
                    exchange(root, request)
                    return
                if action in ("cancel", "release"):
                    (root / "cancel").touch()
                if action == "release":
                    (root / "release").touch()
                print("finished" if (root / "finished").exists() else "running")
                return
        # An unclean exit may leave descendants. Never infer a safe retry.
        raise ValueError("Inspect abandoned direct worker " + owner)
    if action not in ("start", "detach") or request["identity"] != identity(*compiler_args):
        raise ValueError("Unexpected direct worker or toolchain")
    for tool in request["tools"]:
        if not Path(tool).is_absolute() or not Path(tool).is_file() or not os.access(tool, os.X_OK):
            raise ValueError("Missing registered tool")
    import dtm_endpoint as endpoint
    import phase_worker as phase
    import shutil
    root.mkdir(mode=0o700)
    cleanup = True
    try:
        with (root / "lock").open("xb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if action == "detach":
                cleanup = False
                if not detached(root, endpoint):
                    return
                cleanup = True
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
            if action == "detach":
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
                endpoint.RELEASE = root / "release"
                endpoint.CHANNEL_LIMIT = limits.get("tmpfs_mib", 64) << 20
            signal.alarm(60)
            endpoint.serve(phase, request["machine"], process=owner)
    finally:
        signal.alarm(0)
        os.chdir("/")
        if cleanup:
            shutil.rmtree(root)


if __name__ == "__main__":
    main()
