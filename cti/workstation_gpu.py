"""Submit or resume a one-board OpenCTI application on an SSH GPU workstation."""
import argparse
import base64
import json
import sys
import time
import uuid
from pathlib import Path

from . import remote_gpu
from .backends import h20_worker as worker
from .ssh_hosts import valid_host
from .store import atomic_write, canonical, sha256


def load_profile(path):
    profile = json.loads(path.read_text())
    if profile["scheduler"] != "flock" or not valid_host(profile["host"]):
        raise ValueError("expected a workstation SSH host and flock scheduler")
    for field in ("staging", "nvcc"):
        remote_gpu.absolute(profile[field])
    worker.check_workstation(profile["gpu"])
    return profile


def pin(unit, profile, results, artifacts):
    if not (unit / "tmconfig").is_file():
        raise ValueError("expected an OpenCTI application unit with tmconfig")
    src = unit / "Src"
    inputs = sorted(str(f.relative_to(src)) for f in src.rglob("*") if f.is_file())
    packet = remote_gpu.make_packet(src, inputs, "run-cti-test.sh", [], artifacts,
                                    profile["nvcc"], workstation=profile["gpu"])
    results.mkdir(parents=True, exist_ok=False)
    launcher = remote_gpu.SOURCE.read_bytes()
    plan = {"host":profile["host"], "staging":profile["staging"], "reservation_id":str(uuid.uuid4()),
            "packet_sha256":sha256(packet), "launcher_sha256":sha256(launcher), "artifacts":artifacts}
    atomic_write(results / "packet.json", packet)
    atomic_write(results / "worker.py", launcher)
    atomic_write(results / "plan.json", canonical(plan))


def collect(results):
    plan = json.loads((results / "plan.json").read_text())
    backend = remote_gpu.SshBackend(plan["host"])
    packet = (results / "packet.json").read_bytes()
    launcher = (results / "worker.py").read_bytes()
    if sha256(packet) != plan["packet_sha256"] or sha256(launcher) != plan["launcher_sha256"]:
        raise ValueError("retained attempt no longer matches its pinned inputs")
    backend.transfer(plan, "stage", plan["packet_sha256"], base64.b64encode(launcher).decode(), data=packet)
    backend.transfer(plan, "start-workstation", plan["packet_sha256"])
    deadline = time.monotonic() + 930
    while time.monotonic() < deadline:
        state = json.loads(backend.transfer(plan, "manifest", '["terminal.json"]'))
        if state["files"]["terminal.json"]:
            break
        time.sleep(2)
    else:
        raise ValueError("timed out waiting for remote attempt, resume using the same results directory")
    names = ["terminal.json", "gpu.json", "result.json", "stdout.log", "stderr.log",
             "payload/compare.results", *["payload/" + name for name in plan["artifacts"]]]
    manifest = json.loads(backend.transfer(plan, "manifest", json.dumps(names)))
    cache = results / "objects"
    cache.mkdir(exist_ok=True)
    for name, info in manifest["files"].items():
        if info is not None:
            data = remote_gpu.fetch_artifact(backend, plan, cache, name, info)
            dst = results / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dst, data)
    atomic_write(results / "manifest.json", canonical(manifest))
    print((results / "stdout.log").read_text(errors="replace"))
    terminal = json.loads((results / "terminal.json").read_text())
    if terminal["returncode"] or terminal["inputs_sha256"] != plan["packet_sha256"]:
        print((results / "stderr.log").read_text(errors="replace"), file=sys.stderr)
        return 1
    verdict = json.loads((results / "result.json").read_text())
    return 0 if (verdict["verdict"] == "passed" and verdict["inputs_sha256"] == plan["packet_sha256"]
                 and all(manifest["files"].values()) and (results / "payload/compare.results").read_bytes() == b"") else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_subparsers(dest="action", required=True)
    submit = args.add_parser("submit")
    submit.add_argument("--profile", type=Path, required=True)
    submit.add_argument("--unit", type=Path, required=True)
    submit.add_argument("--artifact", action="append", default=[])
    for command in (submit, args.add_parser("resume")):
        command.add_argument("--results", required=True, type=Path)
    options = parser.parse_args()
    if options.action == "submit":
        pin(options.unit, load_profile(options.profile), options.results, options.artifact)
    return collect(options.results)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, remote_gpu.TransportError) as exc:
        sys.exit(f"GPU workstation: {exc}")
