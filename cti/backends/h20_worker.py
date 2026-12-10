#!/usr/bin/env python3
"""Stage, run, and collect one private, bounded OpenCTI H20 workspace."""
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

LIMIT = 2 * 1024 * 1024
FILE_LIMIT = 1024 * 1024
ARTIFACT_LIMIT = 16 * FILE_LIMIT
COLLECTION_LIMIT = 32 * FILE_LIMIT
CHUNK_SIZE = 256 * 1024
PACKET = "opencti.remote-gpu-packet/v1"
FILE = re.compile(r"[A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)*")
RID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
DIGEST = re.compile(r"[0-9a-f]{64}")


CUDA_FLAGS = frozenset({
    "-g", "-G", "-lineinfo", "--generate-line-info", "--use_fast_math", "--fmad=true", "--fmad=false",
})
CUDA_OPTIMIZATIONS = frozenset({"-O0", "-O1", "-O2", "-O3"})


def checked_compiler_flags(flags):
    if (not isinstance(flags, list) or len(flags) > 17
            or any(not isinstance(flag, str) or flag not in CUDA_FLAGS | CUDA_OPTIMIZATIONS for flag in flags)):
        raise ValueError("Expected approved CUDA compiler options.")
    return flags


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def logical(name):
    if not isinstance(name, str) or len(name) > 200 or not FILE.fullmatch(name) or (
            {".", ".."} & set(name.split("/"))):
        raise ValueError("expected a bounded relative file path")
    return name


def read(path, limit=FILE_LIMIT):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError(f"expected bounded regular file: {path.name}")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(data) != info.st_size or info.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("artifact changed during read")
        return data


def within(root, name, *, missing=False):
    path = root / logical(name)
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink():
            raise ValueError("symbolic links are not permitted in a remote workspace")
    if not missing and not path.exists():
        raise FileNotFoundError(name)
    return path


def publish(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(encoded(value))
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def stage(root, work, expected, launcher):
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT or digest(raw) != expected or json.loads(raw)["schema"] != PACKET:
        raise ValueError("staged input packet failed digest or version verification")
    with tempfile.TemporaryDirectory(dir=root, prefix=".opencti-phase5-") as temp:
        pending = Path(temp) / "workspace"
        pending.mkdir(mode=0o700)
        (pending / "packet.json").write_bytes(raw)
        runner = pending / "worker.py"
        runner.write_bytes(launcher)
        runner.chmod(0o700)
        try:
            pending.rename(work)
        except OSError:
            if (work.is_symlink() or read(work / "packet.json", LIMIT) != raw
                    or read(work / "worker.py") != launcher):
                raise ValueError("remote workspace already contains different inputs")


# This profile also travels with the standalone worker staged on the Slurm host.
PROFILE = {
    "label": "NVIDIA H20 / sm_90",
    "target": "cuda/sm_90",
    "gpu_model": "H20",
    "compute_capability": "9.0",
    "gpu_count": 8,
}


def inventory(spec):
    host = socket.gethostname()
    node = os.environ.get("SLURMD_NODENAME") or os.environ.get("SLURM_JOB_NODELIST") or host.split(".", 1)[0]
    if spec.get("expected_node", node) != node:
        raise ValueError(f"the allocation is on {node}, outside the selected H20 target")
    query = ["nvidia-smi", "--query-gpu=name,uuid,compute_cap,driver_version",
             "--format=csv,noheader"]
    rows = subprocess.check_output(query, text=True, timeout=12)
    gpus = [dict(zip(("name", "uuid", "compute_cap", "driver"), row))
            for row in csv.reader(rows.splitlines(), skipinitialspace=True)]
    visible = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    assigned = os.environ.get("SLURM_JOB_GPUS", "")
    listed = visible.split(",") if visible else []
    distinct = {gpu["uuid"] for gpu in gpus}
    if (len(gpus) != spec["gpu_count"] or len(distinct) != len(gpus)
            or not assigned or len(set(listed)) != spec["gpu_count"]
            or any(not re.search(r"\bH20\b", gpu["name"]) or gpu["compute_cap"] != "9.0" for gpu in gpus)):
        raise ValueError(f'the allocation did not expose {spec["gpu_count"]} compatible {PROFILE["gpu_model"]} GPUs')
    nvcc = subprocess.check_output([spec["nvcc"], "--version"], text=True, timeout=12).strip()
    return {"hostname": host, "node": node, "slurm_job": os.environ["SLURM_JOB_ID"],
            "gpus": gpus, "visible_devices": visible, "assigned_devices": assigned, "nvcc": nvcc,
            "target": spec["target"], "inputs_sha256": spec["inputs_sha256"]}


def execute(work, expected):
    raw = read(work / "packet.json", LIMIT)
    if digest(raw) != expected:
        raise ValueError("pinned packet changed before the job started")
    packet = json.loads(raw)
    if packet["schema"] != PACKET or not os.environ.get("SLURM_JOB_ID"):
        raise ValueError("this workload requires a Slurm allocation and a v1 packet")
    settings = packet["settings"]
    flags = checked_compiler_flags(settings.get("compiler_flags", []))
    publish(work / "gpu.json", inventory({**settings, "inputs_sha256": expected}))
    payload = work / "payload"
    payload.mkdir(mode=0o700)
    for name, item in packet["files"].items():
        path = within(payload, name, missing=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(base64.b64decode(item["data"], validate=True))
        path.chmod(0o700 if item["executable"] else 0o600)
    entry = within(payload, settings["entry"])
    print(f"OpenCTI staged inputs SHA-256: {expected}", flush=True)
    started = time.monotonic()
    environment = {**os.environ, "NVCC": settings["nvcc"]}
    if "compiler_flags" in settings:
        environment["NVCC_APPEND_FLAGS"] = " ".join(flags)
    result = subprocess.run([str(entry), *settings["argv"]], cwd=payload, env=environment, check=False)
    try:
        marker = read(within(payload, "compare.results"))
    except FileNotFoundError:
        marker = None
    if marker is not None and marker:
        verdict, tag = "failed", "DiffPgmOut"
    elif result.returncode:
        verdict, tag = "failed", "ExecErr"
    elif marker is None:
        verdict, tag = "incomplete", "MissingComparison"
    else:
        verdict, tag = "passed", "SuccessExec"
    publish(work / "result.json", {"verdict": verdict, "tag": tag, "returncode": result.returncode,
                                    "elapsed_seconds": round(time.monotonic() - started, 3),
                                    "inputs_sha256": expected})
    return 0 if verdict == "passed" else 1


def artifact_range(path, start=0, length=0):
    """Hash a bounded regular artifact and optionally return one verified range."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > ARTIFACT_LIMIT:
            raise ValueError("Expected a bounded regular remote artifact")
        if start < 0 or length < 0 or length > CHUNK_SIZE or start + length > before.st_size:
            raise ValueError("Artifact range exceeds the verified object")
        checksum = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            block = stream.read(min(remaining, CHUNK_SIZE))
            if not block:
                raise ValueError("Remote artifact changed during transfer")
            checksum.update(block)
            remaining -= len(block)
        stream.seek(start)
        data = stream.read(length)
        after = os.fstat(stream.fileno())
        if len(data) != length or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Remote artifact changed during transfer")
    return {"size": before.st_size, "sha256": checksum.hexdigest()}, data


def manifest(work, names):
    files, total = {}, 0
    for name in names:
        try:
            info, _ = artifact_range(within(work, name))
        except FileNotFoundError:
            files[name] = None
            continue
        total += info["size"]
        if total > COLLECTION_LIMIT:
            raise ValueError("collected evidence exceeds the aggregate size limit")
        files[name] = info
    return {"files": files}


def transfer(argv):
    action, root, rid, *args = argv
    if not RID.fullmatch(rid):
        raise ValueError("invalid reservation ID")
    root = Path(root).resolve(strict=True)
    if root == Path("/"):
        raise ValueError("invalid staging root")
    work = root / ("phase5-" + rid)
    if work.is_symlink():
        raise ValueError("unexpected remote workspace link")
    if action == "stage":
        stage(root, work, args[0], base64.b64decode(args[1], validate=True))
    elif action == "manifest":
        print(json.dumps(manifest(work, json.loads(args[0]))))
    elif action == "fetch":
        data = read(within(work, args[0]))
        if digest(data) != args[1]:
            raise ValueError("artifact digest changed during transfer")
        sys.stdout.buffer.write(data)
    elif action == "fetch-range":
        name, expected, offset, length = args
        if not DIGEST.fullmatch(expected) or not re.fullmatch(r"[0-9]{1,8}", offset) or not re.fullmatch(r"[0-9]{1,8}", length):
            raise ValueError("Invalid artifact range request")
        info, data = artifact_range(within(work, name), int(offset), int(length))
        if info["sha256"] != expected:
            raise ValueError("artifact digest changed during transfer")
        sys.stdout.buffer.write(data)
    elif action in {"ack", "cleanup"}:
        expected, = args
        if not DIGEST.fullmatch(expected):
            raise ValueError("invalid collection digest")
        receipt = work / "collection-ack.json"
        value = {"reservation_id": rid, "manifest_sha256": expected}
        if receipt.exists():
            if json.loads(read(receipt)) != value:
                raise ValueError("remote collection acknowledgement differs")
        elif action == "ack":
            publish(receipt, value)
        elif work.exists():
            raise ValueError("collection has not been acknowledged")
        if action == "cleanup" and work.exists():
            shutil.rmtree(work)
    else:
        raise ValueError("unknown transfer action")


if __name__ == "__main__":
    if len(sys.argv) == 2 and DIGEST.fullmatch(sys.argv[1]):
        sys.exit(execute(Path(__file__).resolve().parent, sys.argv[1]))
    transfer(sys.argv[1:])
