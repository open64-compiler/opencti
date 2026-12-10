"""Compare native application and script adapters with the FT15 stock controls."""

import argparse
import json
from pathlib import Path
import sys
import tarfile
from io import BytesIO
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adapters.regression_catalog import ResolutionError
from cti.backends.docker import DockerWorker
from cti.catalog import Catalog
from cti.ingest import Evidence, PHASE0
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, INPUT_ROOT, pack
from cti.store import Store
sys.path.insert(0, str(ROOT / 'validation/phase0/legacy'))
from run_ft15 import fixtures as build_fixtures
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke
from validation.phase3.check_p3_02 import legacy_control, settings, write


HOOK = f"../../../..{INPUT_ROOT}/dependencies/"
SCRIPT = "ScriptSuites/FT15Files"
COLLECTOR = """#!/usr/bin/python3
import json, sys, time
from pathlib import Path
root = Path(sys.argv[1])
config = json.loads((root / 'collection.json').read_bytes())
(root / 'collector-witness').write_text('private enumeration')
if config.get('hold'):
    time.sleep(20)
sys.exit(config['exit']) if config.get('exit') else print(' '.join(config['tests']))
"""


def fixtures():
    result = {}
    with TemporaryDirectory() as folder:
        root = Path(folder)
        build_fixtures(root)
        fixture = root / "fixtures"
        for unit in sorted((fixture / "groups").glob("*/*")):
            for path in sorted(unit.rglob("*")):
                if path.is_symlink():
                    if Path(path.readlink()).is_absolute():
                        target = root / Path(path.readlink()).relative_to("/")
                    else:
                        target = path.resolve()
                    if target.is_file():
                        result[str(path.relative_to(fixture))] = Entry(target.stat().st_mode & 0o777, target.read_bytes())
                    elif target.is_dir():
                        for leaf in sorted(target.rglob("*")):
                            actual = root / Path(leaf.readlink()).relative_to("/") if leaf.is_symlink() and Path(leaf.readlink()).is_absolute() else leaf
                            if actual.is_file():
                                result[str((path / leaf.relative_to(target)).relative_to(fixture))] = Entry(
                                    actual.stat().st_mode & 0o777, actual.read_bytes())
                elif path.is_file():
                    result[str(path.relative_to(fixture))] = Entry(path.stat().st_mode & 0o777, path.read_bytes())
        for name in ("Applications", "ScriptSuites"):
            result[f"groups/{name}/tmconfig"] = Entry(0o644, (fixture / "groups" / name / "tmconfig").read_bytes()
                       .replace(b"../../../../fixtures/hooks/collector.py", (HOOK + "collector.py").encode()))
        result["dependencies/collector.py"] = Entry(0o755, COLLECTOR.encode())
        result["dependencies/run_hook.py"] = Entry(0o755, (fixture / "hooks/run_hook.py").read_bytes())
    app = "groups/Applications/"
    result[app + "FT15Hook/tmconfig"] = Entry(0o644, f"APPLICATION_RUN_HOOK={INPUT_ROOT}/dependencies/run_hook.py\n".encode())
    for name in ("Pass", "Missing", "Stale"):
        for path, value in list(result.items()):
            if path.startswith(app + "FT15Hook/Src/"):
                result[path.replace("FT15Hook", "FT15" + name)] = value
        result[app + f"FT15{name}/Src/settings.json"] = Entry(0o644, b'{"mode":"success"}\n')
    for name in ("Missing", "Stale"):
        result[app + f"FT15{name}/tmconfig"] = result[app + "FT15Hook/tmconfig"]
    result[app + "FT15Stale/Src/compare.results"] = Entry(0o644, b"")
    result[app + "FT15Stale/Src/settings.json"] = Entry(0o644, b'{"mode":"check_failure"}\n')
    result[app + "tmconfig"] = result[app + "tmconfig"]._replace(
        data=result[app + "tmconfig"].data.replace(b"FT15Hook\n", b"FT15Hook FT15Pass FT15Missing FT15Stale\n"))
    return result


def packet(entries, unit):
    return pack({**entries, "run.opt": Entry(0o644, settings(unit))})


def phases(store, result):
    return {row["key"][2]: row["data"]["native_result"] for row in store.records()
            if row["kind"] == "attempt" and row["key"][1] == result and "native_result" in row["data"]}


def adapter_run(store, worker, key, packet_bytes):
    plan = resolve_plan(store, packet_bytes, worker.image, stock_defaults=True)
    prepare(store, plan["id"], key)
    return plan, execute(store, key)


def verify_application(store, worker, output, entries):
    raw = packet(entries, "Applications")
    plan, app = adapter_run(store, worker, "ft15-app", raw)
    stock, _ = legacy_control(output / "stock-application", worker, raw)
    expected = {"FT15Compile": "CompileErr", "FT15Check": "ExecErr", "FT15Marker": "DiffPgmOut",
                "FT15Hook": "ExecErr", "FT15Pass": "SuccessExec", "FT15Missing": "ExecErr", "FT15Stale": "ExecErr"}
    expected = {"Applications/" + name: tag for name, tag in expected.items()}
    require({entry["test"]: entry["tag"] for entry in app["attempts"]} == expected, str(app))
    normalized_stock = {name.rsplit("/", 1)[0]: tag for name, tag in stock.items()}
    require(normalized_stock == {**expected, "Applications/FT15Stale": "SuccessExec"}, str(stock))
    catalog = Catalog(store)
    attempts = {item["test"]: item["id"] for item in app["attempts"]}
    def captured(unit):
        return {entry["path"]: store.read_object(entry["sha256"])
                for entry in catalog.manifests[attempts["Applications/" + unit]]["entries"]}
    passed = captured("FT15Pass")
    require(passed["compare.results"] == b"" and passed["configure-calls"] == b"configure\n", str(passed.keys()))
    require(b"/opt/open64/bin/opencc" in passed["build-options.jsonl"] and b"-DFT15_FLAG=15" in passed["build-options.jsonl"],
            "effective compiler and flags did not reach upstream make")
    require(captured("FT15Marker")["compare.results"], "nonempty raw marker missing")
    require("compare.results" not in captured("FT15Stale"), "the preexisting success marker survived validation")
    aid = attempts["Applications/FT15Pass"]
    _, raw_bundle = catalog.replay.bundle(aid, catalog.portable[aid])
    bundle = output / "application-replay.zip"
    bundle.write_bytes(raw_bundle)
    registry = output / "sessions"
    reopened = json.loads(invoke(registry, "open", "--bundle", bundle, "--no-attach", "--json"))
    sid = reopened["session_id"]
    try:
        invoke(registry, "phase", sid, "compile")
        invoke(registry, "phase", sid, "run")
        require(invoke(registry, "exec", sid, "--", "stat", "-c", "%s", "compare.results") == b"0\n", "app replay marker mismatch")
    finally:
        invoke(registry, "remove", sid)
    return {"native": app, "stock": normalized_stock, "plan": plan["id"], "replay": True}


def verify_generated_application(store, worker, output):
    evidence = Evidence(PHASE0 / "legacy/evidence/ft08-001")
    entries = {}
    with tarfile.open(fileobj=BytesIO(evidence.read("sealed-evidence/initial-source.tar.gz"))) as archive:
        for member in archive:
            if member.isfile() and "groups/Applications/" in member.name:
                prefix = member.name.split("groups/", 1)[1]
                entries["groups/" + prefix] = Entry(member.mode & 0o777, archive.extractfile(member).read())
    wrapper = "groups/Applications/FT08/Src/Makefile"
    entries[wrapper] = entries[wrapper]._replace(data=entries[wrapper].data.replace(
        b"/fixtures/groups/Applications/FT08/Src", b".").replace(
        b"/baseline/approved.out", f"{INPUT_ROOT}/dependencies/approved.out".encode()))
    entries["dependencies/approved.out"] = Entry(0o444, b"approved\n")
    entries["dependencies/setup.sh"] = Entry(0o755, b'#!/bin/sh\nprintf "%s\\n%s\\n" "$1" "$2" > setup-witness\n')
    entries["groups/Applications/FT08/tmconfig"] = Entry(
        0o644, f"APPLICATION_SETUP_HOOKS={HOOK}setup.sh\n".encode())
    raw = packet(entries, "Applications/FT08")
    plan, run = adapter_run(store, worker, "ft08-generated", raw)
    item = run["attempts"][0]
    require(item["tag"] == "DiffPgmOut", str(run))
    catalog = Catalog(store)
    manifest = catalog.manifests[item["id"]]
    files = {entry["path"]: store.read_object(entry["sha256"]) for entry in manifest["entries"]}
    config = json.loads(files["generated/build-config.json"])
    require(config["generation"] == 1 and config["message"] == "captured-failure", str(config))
    require(json.loads(entries["groups/Applications/FT08/Src/settings.json"].data)["generation"] == 0
            and b"Applications/FT08" in files["setup-witness"]
            and files["actual.out"] == b"captured-failure\n", "FT08 initial/generated state changed")
    spec, raw_bundle = catalog.replay.bundle(item["id"], catalog.portable[item["id"]])
    bundle = output / "generated-application-replay.zip"
    bundle.write_bytes(raw_bundle)
    registry = output / "sessions"
    opened = [json.loads(invoke(registry, "open", "--bundle", bundle, "--no-attach", "--json"))["session_id"] for _ in range(2)]
    try:
        first, second = opened
        invoke(registry, "phase", second, "compile")
        invoke(registry, "phase", second, "run", expect=1)
        invoke(registry, "exec", second, "--", "rm", "generated/build-config.json")
        require(invoke(registry, "exec", first, "--", "cat", "generated/build-config.json") == files["generated/build-config.json"],
                "private application replay sessions share generated work")
    finally:
        for sid in opened:
            invoke(registry, "remove", sid)
    return {"plan": plan["id"], "run": run, "private_replay": True, "phases": sorted(spec["phases"])}


def verify_script(store, worker, output, entries):
    raw = packet(entries, "ScriptSuites")
    plan, script = adapter_run(store, worker, "ft15-script", raw)
    stock, _ = legacy_control(output / "stock-script", worker, raw)
    expected = {SCRIPT + "/mismatch.z": "DiffPgmOut", SCRIPT + "/exit7.z": "ScriptTestFailure",
                "ScriptSuites/FT15Unchecked/exit7.z": "SuccessExec", "ScriptSuites/FT15Dirs/case_dir": "DiffPgmOut"}
    require({row["test"]: row["tag"] for row in script["attempts"]} == expected, str(script))
    names = {test: test.removesuffix(".z") for test in expected}
    names["ScriptSuites/FT15Dirs/case_dir"] += "/case_dir"
    require(all(stock.get(name) == expected[test] for test, name in names.items()), str(stock))
    require(all(row["collection"]["changed_private_inputs"] for row in plan["tests"]), "collector changes were not recorded")
    unchecked = phases(store, "ft15-script")["ScriptSuites/FT15Unchecked/exit7.z"]
    require(unchecked["phases"][0]["steps"][0]["returncode"] == 7, str(unchecked))
    catalog = Catalog(store)
    aid = next(row["id"] for row in script["attempts"] if row["test"].startswith("ScriptSuites/FT15Unchecked"))
    files = {entry["path"]: store.read_object(entry["sha256"]) for entry in catalog.manifests[aid]["entries"]}
    require(files["exit7.out"] == b"observed|OUT-1|OUT-2|helper-A|input-A\nERR-1|ERR-2\n",
            "script did not combine stdout before stderr")
    require("collector-witness" not in files, "collector effects leaked into execution inputs")
    diagnostics = {}
    for code, config in {"empty_selection": {"tests": []}, "collector_failed": {"tests": [], "exit": 9},
                         "collector_timeout": {"tests": [], "hold": True},
                         "missing_test_input": {"tests": ["missing.z"]},
                         "unsupported_iterations": {"tests": []}}.items():
        changed = dict(entries)
        changed[f"groups/{SCRIPT}/Src/collection.json"] = Entry(0o644, json.dumps(config).encode())
        if code == "unsupported_iterations":
            changed[f"groups/{SCRIPT}/tmconfig"] = Entry(0o644, b"MULTIPLE_ITERATIONS=2\n")
        try:
            resolve_plan(store, packet(changed, SCRIPT), worker.image, stock_defaults=True)
        except ResolutionError as exc:
            require(exc.code == code, f"expected {code}, got {exc.code}: {exc}")
            diagnostics[code] = str(exc)
        else:
            raise AssertionError(f"control unexpectedly resolved: {code}")
    return {"native": script, "stock": stock, "collector_controls": diagnostics, "plan": plan["id"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    worker.preflight("native-p30405")
    store = Store.create(args.output / "state")
    before = inventory()
    entries = fixtures()
    result = {"application": verify_application(store, worker, args.output, entries),
              "script": verify_script(store, worker, args.output, entries),
              "FT08": verify_generated_application(store, worker, args.output)}
    require(inventory() == before, "adapter controls left Docker resources")
    write(args.output / "receipt.json", result)
    print(args.output / "receipt.json")


if __name__ == "__main__":
    main()
