"""Run native phases alongside stock Test Manager and retained FT11/FT16 controls."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker, WorkerError
from cti.ingest import Evidence, PHASE0, archive_files, import_phase0
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute, get_run, latest, request_cancel
from cti.snapshots import Entry, INPUT_ROOT, pack, read_regular
from cti.store import Store, sha256
from cti.test_manager import DEFAULT_OPTIONS
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require, wait_for

FT11 = PHASE0 / "legacy/evidence/ft11-005"
NORMAL = "Regression/Normal"
STARTED = b"Native interruption control started"
WORKER_SCRIPT = """\
import sys,time
from pathlib import Path
import cti.native_harness as harness
marker = Path(sys.argv.pop(1))
def boundary(name):
    if name == 'before_collection':
        marker.touch()
        while True:
            time.sleep(0.05)
harness.dispatch_boundary = boundary
raise SystemExit(harness.main())
"""


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def settings(unit):
    return (DEFAULT_OPTIONS + f"export SELECTIONS={unit}\n"
            "export CC=/opt/open64/bin/opencc CXX=/opt/open64/bin/openCC\n"
            "export DTM_USE_REAL_WORKDIR=true CTI_REPORT_PASSES=true CLEAN=false SEND_LOG=false\n").encode()


def legacy_control(output, worker, packet):
    """Execute stock TM on the same packet with the same pinned compiler and baseline."""
    input_dir, returned = output / "input", output / "legacy"
    input_dir.mkdir(parents=True, mode=0o700)
    returned.mkdir(mode=0o700)
    (input_dir / "inputs.tar").write_bytes(packet)
    script = f"""\
export CTI_HOME=/opt/cti LC_ALL=C
mkdir -p {INPUT_ROOT}
tar --no-same-owner -xf /cti-input/inputs.tar -C {INPUT_ROOT}
/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f {INPUT_ROOT}/run.opt \\
  -x CTI_GROUPS={INPUT_ROOT}/groups -w /tmp/tm-work -l /cti-output/summary.log run
find /tmp/tm-work -type f '(' -name '*.result' -o -name '*.sh' -o -name '*.env' -o -name '*.out' ')' -print0 \\
  | tar --null -T - -cf /cti-output/results.tar
"""
    code, stdout, state = worker.run(uuid.uuid4().hex, "stock-native-control", ["/bin/bash", "-euo", "pipefail", "-c", script],
                                     [(input_dir, "/cti-input", True), (returned, "/cti-output", False)], timeout=60)
    (returned / "launcher.log").write_bytes(stdout)
    require((code, state) == (0, "exited"), f"stock Test Manager did not finish: {state} {code}; see {returned}")
    files = archive_files(read_regular(returned / "results.tar"))
    results = {name.split("tm-work/", 1)[1].removesuffix(".result"): value.decode().strip()
               for name, value in files.items() if name.endswith(".result") and "/tm-work/" in "/" + name}
    return results, returned


def fixture():
    evidence = Evidence(FT11)
    files = {name.removeprefix("fixtures/"): Entry(0o644, evidence.read(name)) for name in evidence.digests
             if name == "fixtures/groups/Regression/tmconfig" or name.startswith("fixtures/groups/" + NORMAL + "/")}
    files["run.opt"] = Entry(0o644, settings(NORMAL))
    hook = "dependencies/broken-compare.sh"
    files[hook] = Entry(0o755, evidence.read("fixtures/broken-compare.sh"))
    path = f"groups/{NORMAL}/Src/h_compare_error.tmconfig"
    files[path] = files[path]._replace(data=files[path].data.replace(b"../../../../fixtures/broken-compare.sh",
                                                                  f"../../../..{INPUT_ROOT}/{hook}".encode()))
    return pack(files), evidence


def run_pair(output, store, worker):
    packet, original = fixture()
    plan = resolve_plan(store, packet, worker.image, stock_defaults=True)
    prepare(store, plan["id"], "ft11-native")
    native = execute(store, "ft11-native")
    raw, legacy = legacy_control(output, worker, packet)
    reference = original.json("fixtures/expectations.json")
    actual = {attempt["test"]: attempt["tag"] for attempt in native["attempts"]}
    expected = {key: val["required_tag"] for key, val in reference.items() if key.startswith(NORMAL + "/")}
    require(actual == expected, f"native tags differ from the FT11 expectations: {actual}")
    require(native["totals"] == [9, 3, 6], f"incorrect native counts: {native}")
    stock = {test: raw[str(Path(test).with_suffix(""))] for test in expected}
    corrected = NORMAL + "/e_bad_run.c"
    require(stock == {**expected, corrected: "SuccessExec"}, f"stock comparison drifted: {stock}")
    require("TOTAL TESTS=9,  PASS=4,  FAIL=5,  RUNNING=0" in (legacy / "summary.log").read_text(),
            "stock launcher zero exit obscured failed tests")
    observations = {}
    records = store.records()
    for row in records:
        if row["kind"] == "attempt" and row["key"][1] == "ft11-native" and "native_result" in row["data"]:
            observations[row["key"][2]] = row["data"]["native_result"]
    p = observations[NORMAL + "/d_neg_run.c"]["phases"][-1]
    require(p["steps"][-1]["returncode"] == 7 and p["disposition"] == "expected_rejection", "lost raw runtime exit")
    p = observations[NORMAL + "/b_neg_compile.c"]["phases"][-1]
    require(p["steps"][-1]["returncode"] > 0 and p["phase"] == "compile", "lost raw compile rejection")
    require(observations[corrected]["phases"][-1]["steps"][-1]["returncode"] == 0, "raw zero exit was overwritten")
    historical = original.json("worker/normal/reconciliation.json")
    require(any(item["test"] == corrected and item["effective_legacy_tag"] == "SuccessExec" for item in historical["tests"]),
            "original legacy false-pass result was lost")
    require(any(row["kind"] == "attempt" and row["key"][1] == "FT19" and row["data"].get("diagnostic_signal") == "SIGSEGV"
                and row["data"].get("process_signal") == "SIGILL" for row in records), "FT19 signals were conflated")
    return {"native": native, "stock": stock, "correction": corrected, "observations": observations}


def control_packet(unit, config=b"", opts=b"", source=None, more=None):
    stem = "probe"
    program = b"""\
#include <stdio.h>
#include <unistd.h>
int main(void) {
    if (fork() == 0) {
        puts("Native interruption control started");
        fflush(stdout);
        sleep(60);
        return 0;
    }
    sleep(60);
    return 0;
}
"""
    return pack({"run.opt": Entry(0o644, settings(unit) + opts),
                 f"groups/{unit}/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\nTIME_LIMIT=1\n"
                                                  b"RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n"
                                                  b"MASTER_FILE_PATH=../Masters\nOUTPUT_COMPARE=false\n" + config),
                 f"groups/{unit}/Src/{stem}.c": Entry(0o644, source if source is not None else program), **(more or {})})


def controller(store, run_key, marker=None):
    if marker is None:
        argv = [sys.executable, "-B", "-m", "cti.native_harness"]
    else:
        argv = [sys.executable, "-B", "-c", WORKER_SCRIPT, str(marker)]
    return subprocess.Popen([*argv, "--state-dir", str(store.root), "run", run_key], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def return_result(process):
    out, err = process.communicate(timeout=40)
    require(process.returncode == 0, err.decode())
    return json.loads(out)


def run_interruption(output, store, worker):
    unit = "Regression/NativeControl"
    raw = control_packet(unit)
    slow = resolve_plan(store, raw, worker.image, stock_defaults=True)
    timed = resolve_plan(store, control_packet(unit, b"LIMIT_OPTIONS=-s2\n"), worker.image, stock_defaults=True)
    prepare(store, timed["id"], "timeout")
    expired = execute(store, "timeout")
    require(expired["attempts"][0]["tag"] == "LongExec", str(expired))
    prepare(store, slow["id"], "cancel-before")
    request_cancel(store, "cancel-before")
    before = execute(store, "cancel-before")
    require(before["attempts"][0]["status"] == "cancelled" and before["totals"] is None, str(before))
    prepare(store, slow["id"], "cancel-running")
    process = controller(store, "cancel-running")
    try:
        wait_for(lambda: any(STARTED in path.read_bytes() for path in store.root.glob("native-work/*/output/run.0.stdout")), 18)
        require(request_cancel(store, "cancel-running")["state"] == "cancel_requested", "missing durable cancel intent")
        live = return_result(process)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    require(live["attempts"][0]["status"] == "cancelled" and live["totals"] is None, str(live))
    records = store.records()
    attempt = next(row for row in reversed(records) if row["kind"] == "attempt" and row["key"][1] == "cancel-running")
    dispatch = attempt["data"]["native_dispatch"]
    identifier = live["attempts"][0]["id"]
    container = worker.inspect(f"opencti-native-{dispatch['scope'][:16]}-{identifier}", identifier,
                               dispatch["scope"], dispatch["container_id"])
    require(container is not None and container.state == "exited", "cancellation was not confirmed")
    manifest = latest(records, "manifest", attempt["key"])
    partial = next(item for item in manifest["data"]["entries"] if item["path"] == "run.0.stdout")
    require(STARTED in store.read_object(partial["sha256"]), "partial output was lost")
    worker.remove(container)  # only the stopped, unacknowledged validation container

    short = resolve_plan(store, control_packet(unit, source=b"int main(void) { return 0; }\n"), worker.image, stock_defaults=True)
    prepare(store, short["id"], "interrupted-install")
    marker = output / "before-collection"
    process = controller(store, "interrupted-install", marker)
    try:
        wait_for(marker.exists, 18)
    finally:
        process.kill()
        process.wait()
    rows = store.records()
    require(not any(row["kind"] == "collection" and row["key"][1] == "interrupted-install" for row in rows),
            "interruption happened after acknowledgement")
    inspect = DockerWorker.inspect
    reads = []
    def single_disconnect(self, name, owner, scope, identifier=None):
        if identifier is not None and not reads:
            reads.append(identifier)
            raise WorkerError("docker_disconnected", "Injected transient Docker inspection failure")
        if identifier is not None:
            reads.append(identifier)
        return inspect(self, name, owner, scope, identifier)

    with patch.object(DockerWorker, "inspect", single_disconnect):
        recovered = execute(store, "interrupted-install")
    require(len(reads) >= 2 and len(set(reads)) == 1, "the controller did not retry the previously bound worker")
    require(recovered["totals"] == [1, 1, 0] and execute(store, "interrupted-install") == recovered,
            "recovery did not install the result exactly once")
    missing = prepare(store, short["id"], "missing-return")
    ready = output / "missing-return-ready"
    process = controller(store, "missing-return", ready)
    try:
        wait_for(ready.exists, 18)
    finally:
        process.kill()
        process.wait()
    identifier = missing["attempts"][0]["id"]
    (store.root / "native-work" / identifier / "output" / "result.json").unlink()
    lost = execute(store, "missing-return")
    require(lost["totals"] is None and lost["attempts"][0]["status"] == "incomplete", str(lost))
    attempt = next(row for row in reversed(store.records()) if row["kind"] == "attempt" and row["key"][1] == "missing-return")
    dispatch = attempt["data"]["native_dispatch"]
    worker.remove(worker.inspect(f"opencti-native-{dispatch['scope'][:16]}-{identifier}", identifier,
                                 dispatch["scope"], dispatch["container_id"]))
    return {"timeout": expired, "cancel_before": before, "cancel_running": live, "recovered": recovered, "missing": lost}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if ROOT == output or ROOT in output.parents:
        parser.error("Keep validation output outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    worker.preflight("native-p302")
    original = inventory()
    store = Store.create(output / "state")
    import_phase0(store)
    result = {"FT11": run_pair(output, store, worker)}
    print("Native FT11 verdicts matched the expectations and corrected the documented false pass", flush=True)
    result["FT16"] = run_interruption(output, store, worker)
    unit = "Regression/UnknownComparator"
    plan = resolve_plan(store, control_packet(unit, b"OUTPUT_COMPARE=true\nOUTPUT_COMPARE_SCRIPT=" +
                        f"../../../..{INPUT_ROOT}/dependencies/unknown.sh\n".encode(),
                        source=b"int main(void) { return 0; }\n", more={
                            "dependencies/unknown.sh": Entry(0o755, b"#!/bin/sh\nprintf 'FutureResultV99\\n'\n"),
                            f"groups/{unit}/Masters/probe.out": Entry(0o644, b""),
                        }), worker.image)
    prepare(store, plan["id"], "unknown-comparator")
    unknown = execute(store, "unknown-comparator")
    require(unknown["totals"] is None and unknown["attempts"][0]["tag"] == "UnmappedComparator", str(unknown))
    record = next(row for row in reversed(store.records()) if row["kind"] == "attempt" and row["key"][1] == "unknown-comparator")
    require(record["data"]["native_result"]["phases"][-1]["raw_comparator_tag"] == "FutureResultV99", "raw comparator tag lost")
    unknown_container = record["data"]["native_dispatch"]
    aid = unknown["attempts"][0]["id"]
    container = worker.inspect(f"opencti-native-{unknown_container['scope'][:16]}-{aid}", aid,
                               unknown_container["scope"], unknown_container["container_id"])
    if container is not None:
        worker.remove(container)
    result["unknown_comparator"] = unknown

    require(inventory() == original, "validation left unexpected Docker resources")
    write(output / "receipt.json", result)
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
