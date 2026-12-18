"""Validate the registered PGO and DWARF cases in private Linux Docker workspaces."""

import argparse
from io import BytesIO
import json
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen
import runpy
import subprocess
import tempfile
from unittest.mock import patch
from zipfile import ZipFile

from cti.adapters.regression_catalog import ResolutionError
from cti.catalog import Catalog
from cti.ingest import ROOT
from cti.serve import make_server
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.overview import comparison_snapshot
from cti.snapshots import Entry, pack
from cti.store import Store, sha256
from cti.test_launcher import TestLauncher

HERE = Path(__file__).resolve().parent
UNIT = "Regression/CutoverOperations"
SRC = f"groups/{UNIT}/Src/"
MASTER = f"groups/{UNIT}/Masters/"
PHASES = ["pgo-instrument", "pgo-link", "pgo-train", "pgo-save", "compile", "link", "run", "compare"]
COMPILER = "/usr/local/bin/b06-cc"
SYMBOL = b"DWARF subprogram: opencti_debug_marker\n"


def fixture(platform, *, passing):
    declaration = {
        "schema": "opencti.regression-suite/v1", "unit": UNIT,
        "worker": {"platform": platform, "compiler": COMPILER},
        "cases": {
            "profiled.c": {"pgo": "gcc-v1"},
            "debug.c": {
                "post_run": {"script": "check-dwarf", "outputs": ["debug-info.txt", "debug-report.txt"]},
                "output_filters": ["append-dwarf"],
                "tools": ["/usr/bin/readelf", "/usr/bin/awk"],
            },
        },
    }
    case_options = (b"UNIT_DRIVER=regression.pl\nRUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n"
                    b"OPT_LEVEL=2\n")
    files = {SRC + name: Entry(mode, (HERE / "fixtures" / name).read_bytes())
             for name, mode in (("profiled.c", 0o644), ("debug.c", 0o644),
                                ("check-dwarf", 0o755), ("append-dwarf", 0o755))}
    return {
        **files,
        "regression-suite.json": Entry(0o644, json.dumps(declaration, sort_keys=True).encode()),
        "run.opt": Entry(0o644, f'export SELECTIONS={UNIT}\nexport TESTS="profiled.c debug.c"\n'.encode()),
        f"groups/{UNIT}/tmconfig": Entry(0o644, case_options),
        SRC + "debug.tmconfig": Entry(0o644, b'OPT_LEVEL=0\nCC_OPTIONS="-g -gdwarf-4"\n'),
        MASTER + "profiled.out": Entry(0o644, b"total=18\n" if passing else b"total=19\n"),
        MASTER + "debug.out": Entry(0o644, b"result=7\n" + SYMBOL if passing else b"result=7\nDWARF subprogram: different\n"),
    }


def run(store, plan):
    result = execute(store, prepare(store, plan["id"])["run_key"])
    assert result["state"] == "completed", result
    return result, {row["test"].rsplit("/", 1)[-1]: row for row in result["attempts"]}


def artifacts(catalog, identifier):
    return {entry["path"]: entry["sha256"] for entry in catalog.manifests[identifier]["entries"]}


def capture_phases(catalog, identifier):
    return sorted([phase for phase in catalog.items["phase"].values() if phase["attempt_id"] == identifier],
                  key=lambda phase: phase["order"])


def replay(root, catalog, image, platform, pgo, dwarf):
    # Use the session materializer from the previous qualification. In the PGO
    # session, also prove the use compiler reads the retained original profile
    # before running the full saved training and rebuild sequence.
    helpers = runpy.run_path(str(ROOT / "validation/regression-suite/check.py"))
    saved_bundle = catalog.replay.bundle(pgo, catalog.portable[pgo])[1]
    with ZipFile(BytesIO(saved_bundle)) as archive:
        spec = json.loads(archive.read("session.json"))
    assert spec["phases"]["compile"] == [f"profiled.{name}.sh" for name in (*PHASES[:4], "compile", "link")]
    use_only = """
import hashlib
profile = work / 'profiled.pgo-data/profiled.gcda'
expected = hashlib.sha256(profile.read_bytes()).hexdigest()
assert expected == sys.argv[3]
subprocess.run(['/bin/bash', '-ec', '. ./opencti-replay.env; exec ./profiled.compile.sh'], cwd=work, check=True)
assert hashlib.sha256(profile.read_bytes()).hexdigest() == expected
# Running GCC use without the intermediate must fail. Then regenerate it via
# the pinned sequence in this private session.
profile.unlink()
empty = subprocess.run(['/bin/bash', '-ec', '. ./opencti-replay.env; exec ./profiled.compile.sh'],
                       cwd=work, capture_output=True)
assert empty.returncode and b'missing-profile' in empty.stderr, empty.stderr
"""
    check = use_only.replace("sys.argv[3]", repr(artifacts(catalog, pgo)["profiled.pgo-data/profiled.gcda"]))
    helpers["replay"](catalog, root, pgo, "profiled.c", image, platform, "compare", 1, before_phases=check)
    helpers["replay"](catalog, root, dwarf, "debug.c", image, platform, "compare", 1)


def check_retirement_boundaries(store, plan, failed_run, pgo, *, browser=False):
    retained = {row["data"]["sha256"] for row in store.records() if row["kind"] == "pin"}
    server = make_server(0, store.root, enable_launcher=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    snapshot = store.records()
    try:
        with urlopen(origin + "/v1/runs/" + failed_run, timeout=5) as response:
            assert json.load(response)["data"]["id"] == failed_run
        with urlopen(origin + "/v1/test-launch/catalog", timeout=5) as response:
            assert UNIT + "/profiled.c" in {row["id"] for row in json.load(response)["data"]["tests"]}
        try:
            urlopen(origin + "/cgi-bin/webserver_run.cgi", timeout=5)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("a general legacy command endpoint was routed")
        if browser:
            subprocess.run(["node", str(HERE / "check-browser.cjs"),
                            f"{origin}/?run={failed_run}#attempt-{pgo}"], check=True, timeout=60)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert snapshot == store.records() and plan in retained
    for path in ("Scripts/sortUnitList.pm", "Scripts/utils/HPCodeAdvisorReportHook.sh",
                 "bin/CTItmpclean.py", "dtm/bin/rsh.py"):
        assert (ROOT / path).is_file(), path
    retired = ("bin/www/checkin_files.sh",
               "cti_groups/Regression/lno/Src/struct_split_regression.sh",
               "bin/CTItmpclean.sh", "dtm/bin/rsh.sh")
    gateway = ("www/cgi-bin/webserver_run.cgi", "bin/www/webserver_run.pl")
    for path in retired + gateway:
        assert not (ROOT / path).exists() and not (ROOT / path).is_symlink(), path
    return {"campaign": "isolated exact native plans", "read_only_legacy_route_probe": 404,
            "named_results_and_catalog_routes_verified": True, "retained_plan_available": True,
            "legacy_sources_present": True, "retired_shell_paths_absent": list(retired),
            "retired_web_gateway_absent": list(gateway), "journal_unchanged": True,
            "production_retirement": "awaiting site inventory and owner approval"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:b06-regression")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    image, platform = subprocess.check_output(["docker", "image", "inspect", "--format",
        "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True).split()
    oracle_version = subprocess.check_output(["docker", "run", "--rm", "--network", "none", "--read-only",
        "--entrypoint", "/usr/bin/readelf", image, "--version"], text=True).splitlines()[0]
    with tempfile.TemporaryDirectory(prefix="opencti-b11-b13-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as temp:
        root = Path(temp).resolve()
        store = Store.create(root / "state")
        good = fixture(platform, passing=True)
        bad = fixture(platform, passing=False)
        declaration = json.loads(bad["regression-suite.json"].data)
        declaration["cases"]["profiled.c"]["allow_overrides"] = True
        invalid = {**bad, "regression-suite.json": Entry(0o644, json.dumps(declaration).encode())}
        with patch("cti.native_catalog.regression_preflight", side_effect=AssertionError("unexpected worker contact")):
            try:
                resolve_plan(store, pack(invalid), image, native_only=True)
            except ResolutionError as error:
                assert error.code == "invalid_regression_suite" and "standalone" in str(error)
            else:
                raise AssertionError("an ambiguous PGO configuration was accepted")
        declaration["cases"]["profiled.c"].pop("allow_overrides")
        declaration["cases"]["debug.c"]["tools"].append("/usr/bin/opencti-b12-not-installed")
        unavailable = {**good, "regression-suite.json": Entry(0o644, json.dumps(declaration).encode())}
        try:
            resolve_plan(store, pack(unavailable), image, native_only=True)
        except ValueError as error:
            assert "Required registered regression tool is unavailable" in str(error)
            assert "/usr/bin/opencti-b12-not-installed" in str(error)
        else:
            raise AssertionError("a missing specialist tool was accepted")
        plan = resolve_plan(store, pack(good), image, native_only=True)
        passed, _ = run(store, plan)
        assert passed["totals"] == [2, 2, 0], passed
        source_packet = root / "input.tar"
        source_packet.write_bytes(pack(bad))
        mismatch_plan = resolve_plan(store, source_packet.read_bytes(), image, native_only=True)
        source_packet.unlink()
        failed, cases = run(store, mismatch_plan)
        assert failed["totals"] == [2, 0, 2], failed
        assert all(row["tag"] == "DiffPgmOut" for row in cases.values()), cases
        pgo, dwarf = cases["profiled.c"]["id"], cases["debug.c"]["id"]
        catalog = Catalog(store)
        pgo_phases = capture_phases(catalog, pgo)
        assert [row["phase"] for row in pgo_phases] == PHASES, pgo_phases
        assert catalog.items["attempt"][pgo]["test_scope"] == "profile-guided"
        assert "test_scope" not in catalog.items["attempt"][dwarf]
        assert all(type(row["elapsed_ms"]) is int and row["elapsed_ms"] >= 0 for row in pgo_phases)
        pgo_files, dwarf_files = artifacts(catalog, pgo), artifacts(catalog, dwarf)
        assert store.read_object(pgo_files["profiled.pgo-data/profiled.gcda"])[:4] in (b"adcg", b"gcda")
        assert pgo_files["profiled.pgo-instrumented"] != pgo_files["profiled"]
        assert store.read_object(pgo_files["profiled.pgo-training.out"]) == b"total=18\n"
        assert store.read_object(dwarf_files["debug.out"]) == b"result=7\n"
        assert store.read_object(dwarf_files["debug-report.txt"]) == SYMBOL
        assert b"opencti_debug_marker" in store.read_object(dwarf_files["debug-info.txt"])

        with patch.object(TestLauncher, "work"):
            launcher = TestLauncher(ROOT, store, [store], {})
        try:
            submission, inventory = launcher.browse()
            offered = {row["id"]: row for row in submission["tests"]}
            known = {row["id"] for row in inventory.ordered()}
            assert {UNIT + "/profiled.c", UNIT + "/debug.c"} <= offered.keys() & known
            assert not any(choice["editable"] for choice in offered[UNIT + "/profiled.c"]["choices"])
            assert launcher.native_rerun(pgo)["baseline"] == sha256(b"total=19\n")
        finally:
            launcher.close()
        original = {digest: store.read_object(digest) for digest in {*pgo_files.values(), *dwarf_files.values()}}
        replay(root, catalog, image, platform, pgo, dwarf)
        assert all(store.read_object(digest) == data for digest, data in original.items())
        # Same case, target and baseline without PGO must stay incomparable.
        plain = dict(bad)
        declaration = json.loads(plain["regression-suite.json"].data)
        declaration["cases"]["profiled.c"] = {"allow_overrides": False}
        plain["regression-suite.json"] = Entry(0o644, json.dumps(declaration).encode())
        plain["run.opt"] = Entry(0o644, f"export SELECTIONS={UNIT}\nexport TESTS=profiled.c\n".encode())
        _, plain_cases = run(store, resolve_plan(store, pack(plain), image, native_only=True))
        plain_id = plain_cases["profiled.c"]["id"]
        overview = Catalog(store)
        assert overview.items["attempt"][plain_id]["baseline_id"] == catalog.items["attempt"][pgo]["baseline_id"]
        assert "test_scope" not in overview.items["attempt"][plain_id]
        logical = [row for row in comparison_snapshot(overview)[0] if row[0] == UNIT + "/profiled.c"]
        assert len(logical) == 1 and logical[0][3] == "incomparable" and logical[0][4]["id"] == plain_id, logical
        retirement = check_retirement_boundaries(store, mismatch_plan["id"], failed["run_id"], pgo,
                                                 browser=args.browser)
    print(json.dumps({"platform": platform, "image": image, "B11": {
        "pgo_phases": PHASES, "pgo_pass_and_mismatch": True, "captured_profile_consumed": True,
        "missing_profile_rejected": True, "full_replay_retrained": True, "worker_phase_elapsed": True,
        "shared_catalog_membership": True, "pgo_and_plain_comparison_scopes_separate": True,
        "fixed_pgo_options": True, **({"browser_phase_order_and_duration": True} if args.browser else {})},
        "B12": {"tool": oracle_version, "registered_specialist": "DWARF subprogram",
                "frozen_expected_result": SYMBOL.decode().strip(),
                "oracle_sha256": sha256(good[MASTER + "debug.out"].data), "pass_and_mismatch": True,
                "missing_declared_tool_rejected": True, "fresh_replay": "same mismatch",
                "original_evidence_verified": True}, "B13": retirement}, indent=2))


if __name__ == "__main__":
    main()
