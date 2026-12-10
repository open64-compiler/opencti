#!/usr/bin/env python3
"""Qualify native dashboard collection and archive-only H20 GEMM replay."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.remote_gpu import RemoteGpu, SshBackend, make_packet
from cti.store import Store, atomic_write, canonical
from validation.phase1.acceptance import read_json, service
from validation.phase2.check_p2_03 import require


def finish(runner, key):
    runner.advance(key, "submit")
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        result = runner.advance(key, "poll")
        if result.get("remote_ack") == "acknowledged":
            print(key, result["tag"], result["reservation"]["slurm"]["job_id"], flush=True)
            return result
        time.sleep(3)
    raise RuntimeError(f"no verified collection for {key}: {runner.status(key)}")


def inspect(store, item, verdict):
    with service(store) as url:
        attempt = "/v1/attempts/" + item["attempt_id"]
        details = read_json(url, attempt)
        require(details["raw_tag"] == verdict and details["remote"]["allocation"] == "released", str(details))
        files = {entry["path"]: entry["sha256"] for entry in read_json(url, attempt + "/artifacts")["entries"]}
        expected = {"stdout.log", "stderr.log", "gpu.json", "result.json", "compare.results", "gemm.stdout"}
        require(expected <= files.keys(), "dashboard did not return the collected artifacts")
        evidence = {name: store.read_object(files[name]) for name in expected}
    gpu = json.loads(evidence["gpu.json"])
    require(len({gpu["uuid"] for gpu in gpu["gpus"]}) == 8, "expected eight H20 UUIDs")
    require(b"16384 FP32 results match" in evidence["gemm.stdout"], "kernel reference result is missing")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("host", "profile", "staging"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--gemm-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    store = Store.create(args.output / "state")
    runner = RemoteGpu(store)
    route = {field: getattr(args, field) for field in ("host", "profile", "staging")}
    route["minutes"] = 2
    source = args.output / "fixture"
    source.mkdir(mode=0o700)
    for name in ("gemm_driver.cu", "selected.cu"):
        shutil.copyfile(args.gemm_source / name, source / name)
    launcher = source / "gemm-check.sh"
    shutil.copyfile(Path(__file__).with_name(launcher.name), launcher)
    launcher.chmod(0o700)

    def prepare(key, expected):
        (source / "oracle.txt").write_text(expected + "\n")
        packet = make_packet(source, [launcher.name, "gemm_driver.cu", "selected.cu", "oracle.txt"],
                             launcher.name, [], ["gemm.stdout"], "/usr/local/cuda/bin/nvcc",
                             baseline_inputs=["oracle.txt"])
        return runner.prepare(key, packet, route)

    prepare("gemm-correct", "2.84375")
    correct = finish(runner, "gemm-correct")
    correct_evidence = inspect(store, correct, "SuccessExec")
    require(correct_evidence["compare.results"] == b"", "successful comparison marker is nonempty")

    old = prepare("gemm-mismatch", "3.84375")
    failed = finish(runner, "gemm-mismatch")
    failed_evidence = inspect(store, failed, "DiffPgmOut")
    before = store.records()
    runner.cleanup("gemm-mismatch")
    require(runner.status("gemm-mismatch")["cleaned"], "cleanup was not acknowledged")
    source.rename(args.output / "relocated-fixture")

    restored = store.export(args.output / "restored")
    restored.recover()
    require(restored.records() == store.records(), "offline store recovery lost remote records")
    require(inspect(restored, failed, "DiffPgmOut") == failed_evidence, "retained failure evidence changed")
    replay_runner = RemoteGpu(restored)
    plan = replay_runner.replay("gemm-mismatch", "gemm-mismatch-replay")
    require(plan["reservation_id"] != old["reservation_id"] and plan["packet_sha256"] == old["packet_sha256"],
            "the replay did not pin the original evidence under a new reservation")
    recovered = finish(replay_runner, "gemm-mismatch-replay")
    retry_evidence = inspect(restored, recovered, "DiffPgmOut")
    require(retry_evidence["compare.results"] == failed_evidence["compare.results"],
            "replayed numerical mismatch differs from the original")
    unchanged = [record for record in store.records() if record["kind"] in {"phase", "manifest", "collection"}]
    require(unchanged == [record for record in before if record["kind"] in {"phase", "manifest", "collection"}],
            "remote cleanup altered the stored results")
    atomic_write(args.output / "receipt.json", canonical({
        "schema": "opencti.phase5-gemm/v1", "correct": correct, "failure": failed,
        "replay": recovered, "archive_rebuilt": True, "inputs_sha256": old["packet_sha256"],
        "mismatch": failed_evidence["compare.results"].decode().strip(),
    }))
    print(args.output / "receipt.json")


if __name__ == "__main__":
    main()
