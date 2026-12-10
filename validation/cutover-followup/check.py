"""Exercise native reruns, baseline review and failure triage in isolated Docker."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile
from threading import Thread
from unittest.mock import patch
from zipfile import ZipFile

from cti.adapters.native_recipe import build_recipe
from cti.api import APIError
from cti.backends.docker import DockerWorker
from cti.baseline_review import approve, propose
from cti.catalog import Catalog
from cti.failure_analysis import apply, preview
from cti.ingest import ROOT
from cti.native_catalog import prepare, read_stock_options, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.test_launcher import LOCAL, TestLauncher

SUITE = runpy.run_path(str(ROOT / "validation/regression-suite/check.py"))


def inspect(image):
    return subprocess.check_output(["docker", "image", "inspect", "--format",
                                    "{{.Id}} {{.Os}}/{{.Architecture}}", image], text=True).split()


def attempts(store, plan):
    return {item["test"].rsplit("/", 1)[-1]: item for item in
            execute(store, prepare(store, plan["id"] if isinstance(plan, dict) else plan)["run_key"])["attempts"]}


def original_master(catalog, identifier):
    _, bundle = catalog.replay.bundle(identifier, catalog.portable[identifier])
    with ZipFile(BytesIO(bundle)) as files:
        with tarfile.open(fileobj=BytesIO(files.read("baseline.tar"))) as baseline:
            return baseline.extractfile("baseline/expected.out").read()


def parity(legacy, store, native, platform, entries):
    legacy_id, legacy_platform = inspect(legacy)
    options = b'export CC=/usr/local/bin/b06-cc CC_OPTIONS="-fno-diagnostics-show-caret -fdiagnostics-color=never"\n'
    literal = b'export DATA_MODE=-DQUALIFIED=1\n'
    dynamic = b'export DATA_MODE="-D$(printf QUALIFIED)=1"\n'
    # Compare one resolved runtime case with the stock oracle. Its ordinary
    # compiler, link, and run argv have the same meaning on both workers.
    controlled = b"export OUTPUT_MASTER_EMPTY=true RUN_TESTS_PAD_OUTPUT=false\n"
    selection = f"export SELECTIONS={SUITE['UNIT']}\nexport TESTS=mismatch.c\n".encode()
    entries["run.opt"] = Entry(0o644, selection + options + controlled + literal)
    old = {name: data for name, data in entries.items() if name != "regression-suite.json"}
    old["run.opt"] = Entry(0o644, selection + options + controlled + dynamic)
    old[f"groups/{SUITE['UNIT']}/tmconfig"] = Entry(0o644, b"UNIT_DRIVER=regression.pl\n")
    # Historical compiler defaults may be target-specific. Supply the fixture
    # data model and compiler options identically to both readers.
    stock = read_stock_options(DockerWorker(legacy_id, platform=legacy_platform), pack(old), {}, {}, "oracle")
    plan = resolve_plan(store, pack(entries), native, native_only=True)
    tests = {item["id"]: item for item in plan["tests"]}
    assert tests.keys() == stock["catalog"].keys(), (tests.keys(), stock["catalog"].keys())
    test, = tests.values()
    observed = stock["catalog"][test["id"]]
    assert [Path(file["path"]).name for file in test["sources"]] == observed["sources"]
    assert observed["options"]["DATA_MODE"] == test["options"]["DATA_MODE"]["value"] == "-DQUALIFIED=1"
    # The migration adds harness phases. Compare the primary compiler argv
    # from the same recipe adapter with the stock-resolved effective settings.
    stock_test = {**test, "options": {**test["options"], **{
        key: {"value": observed["options"][key]} for key in ("CC", "CC_OPTIONS", "DATA_MODE")}}}
    compile_argv = lambda item: next(phase["argv"] for phase in
                                    build_recipe(item, entries, native_only=True)["phases"] if phase["name"] == "compile")
    assert compile_argv(test) == compile_argv(stock_test)
    return plan, compile_argv(test)[0]


def rejected(callback, error, message):
    try:
        callback()
    except error as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError("Stale or disallowed change was accepted")


def browser_check(store, run, attempt):
    server = make_server(0, store.root, enable_launcher=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/?run={run}#attempt-{attempt}"
        subprocess.run(["node", str(Path(__file__).with_name("check-browser.cjs")), url], check=True, timeout=60)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def exercise(store, image, platform, legacy, *, browser=False):
    entries = SUITE["fixture"](platform)
    path = "regression-suite.json"
    spec = json.loads(entries[path].data)
    spec["cases"]["mismatch.c"]["allow_overrides"] = True
    spec["worker"]["core_mib"] = 2
    entries[path] = Entry(0o644, json.dumps(spec).encode())
    plan = resolve_plan(store, pack(entries), image, native_only=True)
    first = attempts(store, plan)
    mismatch, crash = first["mismatch.c"]["id"], first["crash.c"]["id"]
    before = Catalog(store)
    stored = before.manifests[mismatch]
    expected = original_master(before, mismatch)
    assert expected == b"value=43\n"

    # One local ticket, one selected case, one immutable parent link.
    with patch.object(TestLauncher, "work"):
        launcher = TestLauncher(ROOT, store, [store], {})
    try:
        rejected(lambda: launcher.native_rerun(mismatch, {"flags": "-fplugin=bad.so"}), APIError, "Unsupported")
        options = {"optimization": "2", "flags": "-g"}
        viewed = launcher.native_rerun(mismatch, options)
        assert viewed["editable"] and "-O2" in str(viewed["phases"]) and "-g" in str(viewed["phases"])
        request = {**options, "action": "submit", "request_id": "7" * 32, "review": viewed["review"]}
        rejected(lambda: launcher.native_rerun(mismatch, {**request, "optimization": "1"}), APIError, "Preview")
        ticket = launcher.native_rerun(mismatch, request)
        assert launcher.native_rerun(mismatch, request) == ticket
        launcher.work_once(LOCAL)
        job, = launcher.status(ticket["id"])["jobs"]
        assert job["state"] == "completed", job
    finally:
        launcher.close()
    after = Catalog(store)
    rerun, = [item for item in after.items["attempt"].values() if item["run_id"] == job["run_id"]]
    assert rerun["rerun_of_attempt"] == mismatch
    assert after.items["run"][job["run_id"]]["rerun_of"] == before.items["attempt"][mismatch]["run_id"]
    assert original_master(after, rerun["id"]) == expected

    one = propose(store, mismatch, "fixture author one")
    two = propose(store, rerun["id"], "fixture author two")
    assert one["scope"] == two["scope"] and one["plan"] != two["plan"]
    def vote(item):
        try:
            return approve(store, item["proposal"], item["old"], "fixture reviewer")
        except ValueError as exc:
            assert "Baseline changed" in str(exc)
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        approved, = [result for result in pool.map(vote, [one, two]) if result]
    promoted = attempts(store, approved["plan"])
    assert promoted["mismatch.c"]["status"] == "passed", promoted["mismatch.c"]
    diagnostic = propose(store, first["diagnostic-mismatch.c"]["id"], "fixture diagnostic author")
    diagnostic_plan = approve(store, diagnostic["proposal"], diagnostic["old"], "fixture reviewer")
    assert attempts(store, diagnostic_plan["plan"])["diagnostic-mismatch.c"]["status"] == "passed"
    after = Catalog(store)
    assert after.manifests[mismatch] == stored and original_master(after, mismatch) == expected
    assert original_master(after, promoted["mismatch.c"]["id"]) == b"value=42\n"

    record = after.items["attempt"][crash]
    evidence = record["crash"]
    assert evidence["signal"] == "SIGSEGV" and evidence["compiler"]["sha256"] and evidence["image"] == image
    if "artifact" in evidence:
        core = next(item for item in after.manifests[crash]["entries"] if item["path"] == evidence["artifact"])
        assert store.read_object(core["sha256"]).startswith(b"\x7fELF") and evidence["size"] <= 2 * 1024 * 1024
    else:
        assert evidence["unavailable"]
    snapshot = [crash, mismatch]
    reviewed = preview(store.records(), snapshot, "mark")
    assert len(reviewed["changes"]) == 2
    apply(store, snapshot, "mark", reviewed["review"], "fixture reviewer", "known fixture behavior")
    rejected(lambda: apply(store, snapshot, "mark", reviewed["review"], "fixture reviewer", "stale"), ValueError, "changed")
    repeated = attempts(store, plan)
    after = Catalog(store)
    repeat = after.items["attempt"][repeated["crash.c"]["id"]]
    assert repeat["failure_signature"] == record["failure_signature"] != after.items["attempt"][mismatch]["failure_signature"]
    assert "matched_failure_rule" in repeat and "matched_failure_rule" not in after.items["attempt"][crash]
    withdrawal = preview(store.records(), snapshot, "withdraw")
    apply(store, snapshot, "withdraw", withdrawal["review"], "fixture reviewer", "withdraw fixture rule")
    assert "matched_failure_rule" not in Catalog(store).items["attempt"][repeat["id"]]

    _, argv = parity(legacy, store, image, platform, entries)
    if browser:
        browser_check(store, before.items["attempt"][mismatch]["run_id"], mismatch)
    return {"B07": {"stock_and_native_cases_agree": True, "primary_compile_argv": argv,
                    "reviewed_override": ["-O2", "-g"], "attempt_lineage": True,
                    "rejected_stale_preview": True, "original_master_preserved": True,
                    **({"browser_preview_and_queue": True} if browser else {})},
            "B08": {"concurrent_proposals": 2, "successful_approvals": 1, "promoted_runtime": "passed",
                    "promoted_diagnostic": "passed", "original_replay_master": expected.decode().strip()},
            "B10": {"crash_evidence": {key: value for key, value in evidence.items() if key != "artifact"}
                    | ({"artifact": "ELF core"} if "artifact" in evidence else {}),
                    "same_and_distinct_signatures": True, "future_rule_matched": True,
                    "bulk_version_conflict": True, "withdrawal_audited": True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:b06-regression")
    parser.add_argument("--legacy", default="opencti:phase0-legacy-ft01-ft03")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    image, platform = inspect(args.image)
    with tempfile.TemporaryDirectory(prefix="opencti-cutover-followup-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as temp:
        result = exercise(Store.create(Path(temp).resolve() / "state"), image, platform, args.legacy, browser=args.browser)
    print(json.dumps({"platform": platform, **result}, indent=2))


if __name__ == "__main__":
    main()
