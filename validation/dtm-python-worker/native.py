"""Exercise the packaged Java dTM worker contract on isolated local ARM64 Docker plans."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

UNIT = "Regression/lno"
FIRST = UNIT + "/bug15841.c"
SECOND = UNIT + "/bug16160.c"
MASTER = f"groups/{UNIT}/Masters/bug15841.out"
SLOW = f"groups/{UNIT}/Src/bug16160.c"
MISMATCH = b"Intentional dTM validation mismatch.\n"
RUNNING = {"phase": "run", "state": "running"}


def call(args, code=0):
    result = subprocess.run(args, capture_output=True, timeout=180)
    assert result.returncode == code, result
    return result.stdout


def protocol(output, code):
    lines = output.decode().splitlines()
    assert lines and re.fullmatch(r"PID [1-9][0-9]*", lines[0]), lines
    assert [line for line in lines if "%%RTN%%" in line] == [f"%%RTN%% {code}"], lines


def reject_wrong_dispatch(worker, work, store):
    before = store.records()
    for task in (f"12:1:{UNIT}", f"11:2:{UNIT}", "11:1:Regression/other"):
        protocol(call([worker, "-id=" + task, "-w=" + str(work)], 3), 3)
        assert store.records() == before
        assert not list((work / "TMmsgs").glob("result.*"))
        assert not list((work / "units").glob("*/receipt.json"))
    enumeration = work / "TMmsgs/enumfile.1"
    original = enumeration.read_bytes()
    try:
        enumeration.write_text(FIRST + "\n")
        protocol(call([worker, f"-id=11:1:{UNIT}", "-w=" + str(work)], 3), 3)
        assert store.records() == before
    finally:
        enumeration.write_bytes(original)


def cancel_running(command, work, store):
    """Wait for the actual executable, after the first result is already durable."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(("worker exited before cancellation", process.communicate()))
            attempts = {row["key"][2]: row["data"] for row in store.records() if row["kind"] == "attempt"}
            second = attempts.get(SECOND, {})
            if (second.get("status") == "running"
                    and second.get("native_progress", {}).get("events", [])[-1:] == [RUNNING]):
                assert attempts[FIRST]["status"] == "passed"
                (work / "TMmsgs/dtm_cancel.1").write_text(UNIT + "\n")
                break
            time.sleep(0.1)
        else:
            raise AssertionError("second test did not reach its run phase")
        stdout, stderr = process.communicate(timeout=45)
        assert process.returncode == 5, (process.returncode, stdout, stderr)
        protocol(stdout, 5)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()


def verify_cancellation(store, receipt):
    from cti.native_catalog import retained_plan
    from cti.native_harness import NativeHarness, cancelled, get_run

    records = store.records()
    assert cancelled(records, receipt["run_key"])
    run = get_run(records, receipt["run_key"])["data"]
    assert run["state"] == "incomplete"
    second = next(row["data"] for row in reversed(records) if row["kind"] == "attempt" and row["key"][2] == SECOND)
    assert second["status"] == "cancelled" and RUNNING in second["native_progress"]["events"]
    # Incomplete transfers may retain a stopped container. Only remove our
    # disposable worker after checking engine, container ID, labels and image.
    harness = NativeHarness(store, retained_plan(store, run["native_plan_id"]))
    dispatch = second["native_dispatch"]
    harness.engine(dispatch)
    identifier = receipt["attempts"][1]["id"]
    name = f"opencti-native-{harness.scope[:16]}-{identifier}"
    container = harness.inspect(name, identifier, dispatch["container_id"])
    if container is not None:
        assert container.state in ("exited", "dead"), container
        harness.worker.remove(container)


def replay(root, package, work, store, identifier):
    from cti.catalog import Catalog
    from cti.snapshots import archive_entries
    from cti.store import sha256

    catalog = Catalog(store)
    portable = catalog.portable[identifier]
    roles = portable[2]
    digest = sha256(MISMATCH)
    artifacts = {item["path"]: item["sha256"] for item in catalog.manifests[identifier]["entries"]}
    assert roles["expected.out"] == artifacts["bug15841.out.master"] == digest
    assert store.read_object(digest) == MISMATCH and artifacts["bug15841.out"] != digest
    assert archive_entries(store.read_object(roles["inputs.tar"]), allow_links=True)[MASTER].data == MISMATCH
    _, data = catalog.replay.bundle(identifier, portable)
    bundle = root / "failure.zip"
    bundle.write_bytes(data)
    cli = [package / "tools/cti-session", "--state-dir", root / "sessions"]
    phases = {"compile": 0, "run": 0, "compare": 1}
    # Make the shared campaign inaccessible at its original path during replay.
    parked = work.rename(root / "offline")
    try:
        session = json.loads(call([*cli, "open", "--bundle", bundle, "--json", "--no-attach"]))
        session_id = session["session_id"]
        try:
            assert session["readiness"]["replay_ready"] and session["cwd"].endswith("/" + UNIT)
            for phase, code in phases.items():
                call([*cli, "phase", session_id, phase], code)
        finally:
            call([*cli, "remove", session_id])
    finally:
        parked.rename(work)
    assert bundle.read_bytes() == data and store.read_object(digest) == MISMATCH
    return {"baseline_sha256": digest, "private_replay_exit_codes": phases}


def check(root, package, image, original, *, cancel):
    from cti.snapshots import Entry, archive_entries, pack
    from cti.store import Store

    root.mkdir()
    entries = archive_entries(original)
    if cancel:
        entries[SLOW] = Entry(0o644, b"#include <unistd.h>\nint main(void) { sleep(30); return 0; }\n")
    else:
        entries[MASTER] = Entry(0o644, MISMATCH)
    archive = root / "inputs.tar"
    archive.write_bytes(pack(entries))
    config = root / "config.json"
    config.write_text("{}\n")
    source = Store.create(root / "submitter")
    tm = [package / "bin/TM.py", "--state-dir", source.root, "--config", config]
    plan = json.loads(call([*tm, "plan", "--archive", archive, "--image", image]))
    assert plan["tests"] == [FIRST, SECOND] and plan["platform"] == "linux/arm64"
    archive.unlink()
    work = root / "shared"
    group = json.loads(call([*tm, "stage-dtm", "--plan", plan["plan_id"], "--group", "11", "--work-dir", work]))
    assert group == json.loads((work / "dtm-group.json").read_bytes())
    assert group["parent_plan_id"] == plan["plan_id"] and group["group"] == "11"
    assert list(group["tasks"]) == ["1"] and group["tasks"]["1"]["unit"] == UNIT
    source.root.rename(root / "submitter-offline")
    assert (work / "TMUnits").read_text().split() == ["1", UNIT]
    assert (work / "TMmsgs/enumfile.1").read_text().splitlines() == plan["tests"]
    store = Store(work / "units/1/state")
    result = work / "TMmsgs/result.1"
    saved = work / "units/1/receipt.json"
    worker = package / "dtm/bin/dtm_runUTM.py"
    command = [worker, f"-id=11:1:{UNIT}", "-w=" + str(work)]
    if cancel:
        cancel_running(command, work, store)
        code, tags, statuses = 5, ["SuccessExec", "Cancelled"], ["passed", "cancelled"]
    else:
        reject_wrong_dispatch(worker, work, store)
        protocol(call(command), 0)
        code, tags, statuses = 0, ["DiffPgmOut", "SuccessExec"], ["failed", "passed"]
    receipt = json.loads(saved.read_bytes())
    assert receipt["group"] == "11" and receipt["task"] == "1" and receipt["parent_plan_id"] == plan["plan_id"]
    assert all(receipt[key] == value for key, value in group["tasks"]["1"].items())
    assert [(item["test"], item["status"]) for item in receipt["attempts"]] == list(zip(plan["tests"], statuses))
    assert result.read_text().splitlines() == [f"{test} {tag}" for test, tag in zip(plan["tests"], tags)]
    before = store.records(), saved.read_bytes(), result.read_bytes()
    report = {"classic_results": dict(zip(plan["tests"], tags)), "dispatch_exit": code}
    if cancel:
        verify_cancellation(store, receipt)
        report["cancel_during_run"] = True
    else:
        assert receipt["totals"] == [2, 1, 1]
        assert [item["tag"] for item in receipt["attempts"]] == tags
        report.update(replay(root, package, work, store, receipt["attempts"][0]["id"]))
        report["wrong_group_task_unit_and_enumeration_rejected"] = True
    protocol(call(command, code), code)
    assert before == (store.records(), saved.read_bytes(), result.read_bytes())
    report["duplicate_delivery_unchanged"] = True
    return report


@contextmanager
def isolated_path(root):
    restricted = root / "path"
    restricted.mkdir()
    for tool in ("python3", "docker"):
        (restricted / tool).symlink_to(shutil.which(tool))
    previous, environment = Path.cwd(), os.environ.copy()
    try:
        os.environ.update(PATH=str(restricted), PYTHONDONTWRITEBYTECODE="1")
        os.environ.pop("PYTHONPATH", None)
        os.chdir(root)
        assert shutil.which("perl") is None
        yield
    finally:
        os.chdir(previous)
        os.environ.clear()
        os.environ.update(environment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="extracted Perl-free release root")
    parser.add_argument("--worker", required=True, help="full local ARM64 worker image ID")
    args = parser.parse_args()
    package = args.package.resolve(strict=True)
    if (package / "opencti/cti/release-tests.json").is_file():
        package /= "opencti"
    if not (package / "cti/release-tests.json").is_file():
        parser.error("--package must point at an extracted Perl-free release")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(package))
    from cti.backends.docker import DockerWorker
    from cti.store import sha256

    if not re.fullmatch("sha256:[0-9a-f]{64}", args.worker):
        parser.error("--worker must be a full sha256 image ID")
    packet = package / "cti_regression/lno-inputs.tar"
    original = packet.read_bytes()
    with tempfile.TemporaryDirectory(prefix="dtm-native-") as tmp, isolated_path(Path(tmp).resolve()):
        root = Path(tmp).resolve()
        DockerWorker(args.worker, platform="linux/arm64").verify_runtime()
        call(["docker", "run", "--rm", "--pull=never", "--network", "none", "--platform", "linux/arm64",
              "--read-only", "--entrypoint", "/bin/sh", args.worker, "-ec", "! command -v perl"])
        evidence = {"image": args.worker, "fixture_sha256": sha256(original),
                    "failure": check(root / "failure", package, args.worker, original, cancel=False),
                    "cancellation": check(root / "cancel", package, args.worker, original, cancel=True)}
        assert packet.read_bytes() == original
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
