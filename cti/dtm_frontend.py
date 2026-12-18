"""Pinned local CUDA generation for managed dTM GPU applications."""
import base64
import fcntl
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from uuid import uuid4

from . import remote_gpu
from .backends import h20_worker as worker
from .dtm_pools import check, save
from .snapshots import read_regular
from .store import atomic_write, sha256

PROFILE_ARTIFACTS = ("profile.nsys-rep", "profile.csv")
FRONTEND_SCHEMA = "opencti.dtm-frontend/v1"
EVIDENCE_LIMIT = 16 * 1024 * 1024


def configured_plan(source, frontend, profile):
    """Capture a locally approved source recipe and immutable frontend image."""
    unit = Path(source["unit"])
    image = frontend["image"]
    check(re.fullmatch(r"sha256:[0-9a-f]{64}", image) and profile in ("none", "nsys"),
          "Select an immutable frontend image and an approved profiler")
    check(re.fullmatch(r"sm_[0-9]{2,3}", source["target"])
          and re.fullmatch(r"[A-Za-z0-9_.-]+", source["device"])
          and type(source["frontend_timeout_seconds"]) is int
          and 5 <= source["frontend_timeout_seconds"] <= 1800,
          "Invalid CUDA generation requirements")
    inputs = sorted(str(f.relative_to(unit)) for directory in ("Src", "compiler")
                    for f in (unit / directory).rglob("*") if f.is_file())
    inputs.extend(name for name in ("rebuild.sh", "tmconfig") if (unit / name).is_file())
    packet = remote_gpu.make_packet(unit, inputs, "Src/run-cti-test.sh", [], [], "/usr/local/cuda/bin/nvcc")
    members = json.loads(packet)["files"]
    generated = worker.logical(source["generated_cuda"])
    frontend_inputs = [worker.logical(name) for name in source["frontend_inputs"]]
    evidence = [worker.logical(name) for name in source["evidence"]]
    check(frontend_inputs and len(set(frontend_inputs)) == len(frontend_inputs)
          and all("Src/" + f in members for f in frontend_inputs)
          and "compiler/compile.sh" in members and "compiler/bind-launch.py" in members
          and generated in evidence and "openpy.log" in evidence and "whirl2c.log" in evidence
          and "openpy.phase.t" in evidence and "Src/run-cti-test.sh" in members,
          "Incomplete pinned OpenPy frontend recipe")
    artifacts = [worker.logical(name) for name in source["artifacts"]]
    if profile == "nsys":
        artifacts.extend(PROFILE_ARTIFACTS)
    check(len(set(artifacts)) == len(artifacts)
          and not any(name.startswith("frontend/") for name in artifacts)
          and not set(artifacts) & {"terminal.json", "packet.json", "worker.py", "remote-manifest.json"},
          "Duplicate or reserved output artifact")
    return packet, {
        "schema": FRONTEND_SCHEMA, "image": image, "revision": frontend.get("revision"),
        "device": source["device"], "inputs": frontend_inputs, "generated_cuda": generated,
        "evidence": evidence, "timeout_seconds": source["frontend_timeout_seconds"],
        "artifacts": artifacts, "profiler": profile,
        "profile_entry": worker.logical(source["profile_entry"]) if profile == "nsys" else None,
    }


def materialize(packet, directory):
    for name, item in json.loads(packet)["files"].items():
        path = worker.within(directory, name, missing=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(item["data"], validate=True))
        path.chmod(0o700 if item["executable"] else 0o600)


def docker(*args, timeout=20):
    return subprocess.run(["docker", *args], capture_output=True, timeout=timeout, check=False)


def stop_container(name, ticket):
    """Remove only the named frontend container owned by this durable attempt."""
    info = docker("container", "inspect", name)
    if info.returncode:
        if b"No such" in info.stderr:
            return
        raise ValueError("Cannot confirm frontend container state")
    labels = json.loads(info.stdout)[0]["Config"].get("Labels") or {}
    if labels.get("opencti.frontend") != ticket:
        raise ValueError("Frontend container identity differs")
    result = docker("rm", "-f", name, timeout=30)
    if result.returncode:
        raise ValueError("Cannot stop frontend container")


def retained(directory, receipt):
    """Recheck every retained byte before binding or collecting the GPU run."""
    files = {}
    for name, digest in receipt["evidence"].items():
        data = read_regular(directory / "frontend-evidence" / worker.logical(name), EVIDENCE_LIMIT)
        if sha256(data) != digest:
            raise ValueError("Changed retained frontend evidence")
        files["frontend/" + name] = data
    if receipt.get("packet_sha256"):
        packet = read_regular(directory / "prepared-packet.json", worker.LIMIT)
        if sha256(packet) != receipt["packet_sha256"]:
            raise ValueError("Changed generated GPU packet")
    files["frontend/receipt.json"] = (directory / "frontend-receipt.json").read_bytes()
    return files


def build(directory, plan, packet):
    """Run one pinned compiler image on the controller and publish its output atomically."""
    directory.mkdir(mode=0o700, exist_ok=True)
    receipt_path = directory / "frontend-receipt.json"
    with (directory / "frontend.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if receipt_path.exists():
            previous = json.loads(read_regular(receipt_path))
            retained(directory, previous)
            return previous

        spec = plan["frontend"]
        start = time.time()
        cancel = directory / "frontend.cancel"
        name = "opencti-frontend-" + directory.name
        if any(directory.glob("frontend-*")):
            stop_container(name, directory.name)
        attempt = directory / ("frontend-" + uuid4().hex)
        attempt.mkdir(mode=0o700)
        unit = attempt / "input"
        stage = attempt / "compiler"
        unit.mkdir(mode=0o700)
        stage.mkdir(mode=0o700)
        materialize(packet, unit)
        for filename in spec["inputs"]:
            target = stage / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(unit / "Src" / filename, target)
        output = attempt / "frontend.stdout"
        errors = attempt / "frontend.stderr"
        code = 130 if cancel.exists() else 1
        generated_packet = None
        process_started = False
        with output.open("wb") as stdout, errors.open("wb") as stderr:
            if not cancel.exists():
                try:
                    image = docker("image", "inspect", spec["image"])
                    details = json.loads(image.stdout)[0] if image.returncode == 0 else {}
                    check(details.get("Id") == spec["image"] and details.get("Architecture") == "amd64",
                          "Pinned Linux amd64 frontend image is unavailable")
                    revision = (details["Config"].get("Labels") or {}).get("org.opencontainers.image.revision")
                    check(not spec.get("revision") or revision == spec["revision"], "Frontend revision mismatch")
                    # Use the approved compile and binding scripts inside the pinned image.
                    command = ["docker", "run", "--rm", "--pull=never", "--network", "none",
                               "--platform", "linux/amd64", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                               "--cpus", "2", "--memory", "8g", "--pids-limit", "512",
                               "--name", name, "--label", "opencti.frontend=" + directory.name,
                               "-v", str(stage) + ":/stage", "-v", str(unit / "Src") + ":/unit",
                               "-v", str(unit / "compiler") + ":/recipe:ro", "--entrypoint", "/bin/bash", spec["image"],
                               "-ec", '/bin/bash /recipe/compile.sh "$1" "$2"; test -s "/stage/$3"; '
                                      'cp "/stage/$3" "/unit/$3"; '
                                      'python3 /recipe/bind-launch.py /unit /stage/openpy.phase.t',
                               "opencti-frontend", plan["requirements"]["target"], spec["device"], spec["generated_cuda"]]
                    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                               pass_fds=(lock.fileno(),))
                    process_started = True
                    deadline = time.monotonic() + spec["timeout_seconds"]
                    while process.poll() is None:
                        if cancel.exists() or time.monotonic() >= deadline:
                            code = 130 if cancel.exists() else 124
                            stop_container(name, directory.name)
                            process.wait(timeout=30)
                            break
                        time.sleep(.2)
                    else:
                        code = process.returncode
                    if code == 0:
                        generated = read_regular(stage / spec["generated_cuda"], worker.FILE_LIMIT)
                        check(generated and generated == read_regular(unit / "Src" / spec["generated_cuda"], worker.FILE_LIMIT),
                              "Generated CUDA was not transferred into the application")
                        source = unit / "Src"
                        inputs = sorted(str(f.relative_to(source)) for f in source.rglob("*") if f.is_file())
                        generated_packet = remote_gpu.make_packet(source, inputs, "run-cti-test.sh", [],
                                                                  spec["artifacts"], "/usr/local/cuda/bin/nvcc")
                        for filename in spec["evidence"]:
                            read_regular(stage / filename, EVIDENCE_LIMIT)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                    stderr.write((str(error) + "\n").encode())
                    code = code or 1
                    generated_packet = None
        if process_started:
            stop_container(name, directory.name)
        evidence = {"stdout.log": output, "stderr.log": errors}
        for filename in spec["evidence"]:
            path = stage / filename
            if path.is_file():
                evidence["compiler/" + filename] = path
        saved = {}
        for filename, path in evidence.items():
            data = read_regular(path, EVIDENCE_LIMIT)
            dest = directory / "frontend-evidence" / filename
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write(dest, data, mode=0o600)
            saved[filename] = sha256(data)
        receipt = {"state": "completed" if code == 0 else "cancelled" if code == 130 else "failed",
                   "returncode": code, "image": spec["image"], "revision": spec.get("revision"),
                   "target": plan["requirements"]["target"], "started": start, "finished": time.time(),
                   "evidence": saved, "frontend_input_sha256": sha256(packet)}
        if generated_packet is not None:
            atomic_write(directory / "prepared-packet.json", generated_packet, mode=0o600)
            receipt.update(packet_sha256=sha256(generated_packet),
                           cuda_sha256=saved["compiler/" + spec["generated_cuda"]])
        save(receipt_path, receipt)
        return receipt
