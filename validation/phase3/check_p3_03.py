"""Check native regression adaptation and archive-only replay against stock CTI."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.catalog import Catalog
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, INPUT_ROOT, pack
from cti.store import Store
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke
from validation.phase3.check_p3_01 import fixtures, UNIT, SUITE
from validation.phase3.check_p3_02 import legacy_control, settings, write


def set_control(entries, name, raw, mode=0o644):
    entries[name] = Entry(mode, raw)


def regression_packet(selected="Regression", tests=""):
    entries, _ = fixtures()
    set_control(entries, "run.opt", settings(selected) + f'export TESTS="{tests}"\n'.encode())
    entries.pop("extra.opt")
    set_control(entries, "groups/Regression/tmconfig", b"CHILDREN=Adoption\nUNIT_DRIVER=regression.pl\n"
                                                       b"RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n"
                                                       b"RUN_TESTS_CHECK_CORE=false\nMASTER_FILE_PATH=../Masters\n")
    for flag in ("native_case", "compile_only"):
        set_control(entries, SUITE + f"/Src/{flag}.tmconfig", b"RUN_TESTS=false\nLINK_TESTS=false\n")
    set_control(entries, SUITE + "/Src/compile_only.c", b"int answer(void) { return 42; }\n")
    set_control(entries, SUITE + "/Masters/joined.out", b"")
    set_control(entries, SUITE + "/Src/mismatch.c", b'#include <stdio.h>\nint main(void) { puts("actual"); return 0; }\n')
    set_control(entries, SUITE + "/Src/mismatch.tmconfig", b"RUNTIME_OUTPUT_QUALIFIERS=OPT_LEVEL\nOUTPUT_FILTERS="
                + f"../../../..{INPUT_ROOT}/dependencies/filter.sh\n".encode())
    set_control(entries, SUITE + "/Masters/mismatch.0.out", b"expected\n")
    set_control(entries, "dependencies/filter.sh", b"#!/bin/sh\nsed 's/actual/filtered/' \"$1\"\n", 0o755)
    return pack(entries)


def first_run(store, worker, packet, key):
    plan = resolve_plan(store, packet, worker.image, stock_defaults=True)
    prepare(store, plan["id"], key)
    return execute(store, key)


def run(output, store, worker):
    group = regression_packet()
    path = output / "original-inputs.tar"
    path.write_bytes(group)
    native = first_run(store, worker, group, "sa02-group")
    direct = first_run(store, worker, regression_packet(UNIT), "sa02-direct")
    expected = {"compile_only.c": "SuccessExec", "joined": "SuccessExec", "native_case.C": "SuccessExec",
                "native_case.c": "SuccessExec", "pair.list": "SuccessExec", "rejected.c": "SuccessExec",
                "mismatch.c": "DiffPgmOut"}
    for result in (native, direct):
        tags = {attempt["test"].removeprefix(UNIT + "/"): attempt["tag"] for attempt in result["attempts"]}
        require(tags == expected and result["totals"] == [7, 6, 1], f"unexpected regression verdicts: {tags}")
    raw, _ = legacy_control(output / "stock-suite", worker,
                            regression_packet(tests="compile_only.c joined pair.list rejected.c mismatch.c"))
    for name in ("compile_only.c", "joined", "pair.list", "rejected.c", "mismatch.c"):
        require(raw[f"{UNIT}/{Path(name).stem}"] == expected[name], f"stock verdict differs for {name}: {raw}")
    for index, name in enumerate(("native_case.C", "native_case.c"), 1):
        stock, _ = legacy_control(output / f"stock-case-{index}", worker, regression_packet(UNIT, name))
        require(stock == {f"{UNIT}/native_case": expected[name]}, str(stock))

    lookup = {attempt["test"]: attempt for attempt in native["attempts"]}
    case_ids = [lookup[f"{UNIT}/{name}"]["id"] for name in ("native_case.C", "native_case.c")]
    require(len(set(case_ids)) == 2, "native case-distinct artifacts shared an ID")
    original = lookup[UNIT + "/mismatch.c"]
    catalog = Catalog(store)
    manifest = catalog.manifests[original["id"]]
    files = {entry["path"]: store.read_object(entry["sha256"]) for entry in manifest["entries"]}
    require(files["mismatch.raw.out"] == b"actual\n" and files["mismatch.out"] == b"filtered\n", "filter or raw output missing")
    require(catalog.attempt_data(original["id"], "baseline", "")["original"]["sha256"] ==
            catalog.portable[original["id"]][1]["baseline_sha256"], "catalog lost the exact comparison master")
    bundle = output / "native-replay.zip"
    path.rename(output / "relocated-inputs.tar")
    copy = store.export(output / "restored")
    copy.recover()
    restored = Catalog(copy)
    spec, packet = restored.replay.bundle(original["id"], restored.portable[original["id"]])
    require(set(spec["phases"]) == {"compile", "run", "compare"}, "replay is missing independent phases")
    bundle.write_bytes(packet)
    registry = output / "replay-state"
    opened = json.loads(invoke(registry, "open", "--bundle", bundle, "--no-attach", "--json"))
    sid = opened["session_id"]
    try:
        require(opened["readiness"]["replay_ready"], "native attempt bundle cannot be replayed")
        for phase, expected_exit in (("compile", 0), ("run", 0), ("compare", 1)):
            invoke(registry, "phase", sid, phase, expect=expected_exit)
        require(invoke(registry, "exec", sid, "--", "cat", "mismatch.out") == b"filtered\n", "offline replay differs")
    finally:
        invoke(registry, "remove", sid)
    require(copy.records() == store.records(), "isolated replay changed the original history")
    return {"group": native, "direct": direct, "case_distinct_attempts": case_ids, "stock_comparison": raw,
            "isolated_outputs": {"raw": "actual", "filtered": "filtered", "master": "expected"}, "archive_replay": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if ROOT == output or ROOT in output.parents:
        parser.error("Keep validation output outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    worker.preflight("native-p303")
    before = inventory()
    result = run(output, Store.create(output / "state"), worker)
    require(inventory() == before, "regression controls left Docker resources")
    write(output / "receipt.json", result)
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
