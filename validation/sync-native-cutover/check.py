"""Verify the packaged SYNC compile-only campaign and saved compiler failure."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.catalog import Catalog
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, sha256
from cti_regression import native_local_schedule, native_sync_fetch_schedule, native_sync_schedule

CUTOVER = runpy.run_path(str(ROOT / "validation/lno-native-cutover/check.py"))
SUPPORT = CUTOVER["SUPPORT"]
MARKER = b"opencti isolated sync compiler failure"
CAMPAIGNS = {
    "add-and-fetch": native_sync_schedule,
    "fetch-and-add": native_sync_fetch_schedule,
}
LOCAL = {campaign.name: campaign for campaign in native_local_schedule.CAMPAIGNS.values() if not campaign.runtime}


def stock_result(worker, entries, expected):
    # The stock Test Manager is the selection oracle. The registration is native metadata.
    files, _ = SUPPORT["stock_run"](worker, pack({name: entry for name, entry in entries.items()
                                                 if name != "regression-suite.json"}))
    results = {path.removesuffix(".result") + ".c": data.decode().strip()
               for path, data in files.items() if path.endswith(".result")}
    assert results == expected, results
    assert not any(path.endswith((".link.sh", ".run.sh", ".out")) or ".compare-" in path for path in files)
    return files


def seed_failure(store, entries, worker, stock_worker, tests):
    unit, filename = tests[0].rsplit("/", 1)
    source = f"groups/{unit}/Src/{filename}"
    original = entries[source]
    options = entries["run.opt"]
    selection, matches = re.subn(rb'^export TESTS=.*$', f'export TESTS="{filename}"'.encode(), options.data, flags=re.M)
    assert matches == 1
    changed = {**entries, "run.opt": Entry(options.mode, selection),
               source: Entry(original.mode, b"#error " + MARKER + b"\n" + original.data)}
    expected = {tests[0]: "CompileErr"}
    stock_result(stock_worker, changed, expected)
    plan = resolve_plan(store, pack(changed), worker, native_only=True)
    staged = prepare(store, plan["id"], "sync-pre-cutover-failure")
    result = execute(store, staged["run_key"])
    assert {case["test"]: case["tag"] for case in result["attempts"]} == expected
    failed, = [case["id"] for case in result["attempts"] if case["tag"] == "CompileErr"]
    return staged["run_id"], failed


def verify_parity(store, run_key, stock, tests):
    results = {row["key"][2]: row["data"]["native_result"] for row in store.records()
               if row["kind"] == "attempt" and row["key"][1] == run_key and "native_result" in row["data"]}
    assert set(results) == set(tests)
    for test, result in results.items():
        phase, = result["phases"]
        assert phase["phase"] == "compile"
        step, = phase["steps"]
        argv = step["argv"]
        script = stock[test.removesuffix(".c") + ".compile.sh"].decode()
        command = shlex.split(next(line[2:] for line in script.splitlines() if line.startswith("# /usr/bin/gcc ")))
        assert argv[0] == command[0] == "/usr/bin/gcc"
        opt, = [argument for argument in argv if argument.startswith("-O")]
        assert [argument for argument in command if argument.startswith("-O")] == [opt]
        for arguments in (argv, command):
            assert "-c" in arguments
            assert Path(test).name in {Path(argument).name for argument in arguments}


def verify_sync_membership():
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", native_local_schedule.REVISION,
                                       "--", "cti_groups/Regression/sync/Src"], cwd=ROOT, text=True)
    sources = {Path(path).stem for path in tracked.splitlines() if path.endswith(".c")}
    cases = [*native_sync_schedule.CASES, *native_sync_fetch_schedule.CASES, *native_local_schedule.SYNC.cases]
    assert len(cases) == len(set(cases)) == len(sources) == 81
    assert set(cases) == sources


def replay(release, registry, session, diagnostic, env):
    command = [release / "tools/cti-session", "--state-dir", registry, "phase", session]
    result = subprocess.run([*command, "compile"], cwd=release, env=env, capture_output=True, timeout=45)
    assert result.returncode == 1 and result.stderr == diagnostic, (result.stderr, diagnostic)
    for phase in ("run", "compare"):
        rejected = subprocess.run([*command, phase], cwd=release, env=env, capture_output=True, timeout=30)
        assert rejected.returncode == 2 and b"does not have a captured" in rejected.stderr, rejected.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=(*CAMPAIGNS, *LOCAL), default="add-and-fetch")
    choice = parser.parse_args().family
    module = None
    if choice in LOCAL:
        campaign = LOCAL[choice]
        tests, campaign_name, revision = campaign.tests, campaign.name, native_local_schedule.REVISION
        module = native_local_schedule.__name__
    else:
        campaign = CAMPAIGNS[choice]
        tests = [f"{campaign.UNIT}/{case}.c" for case in campaign.CASES]
        campaign_name, revision = campaign.NAME, campaign.REVISION
    if campaign is native_local_schedule.SYNC:
        verify_sync_membership()
    worker, platform = SUPPORT["inspect"](os.environ.get("CTI_SYNC_NATIVE_IMAGE", "opencti:b06-regression"))
    stock, stock_platform = SUPPORT["inspect"](os.environ.get("CTI_SYNC_STOCK_IMAGE", "opencti:phase0-legacy-ft01-ft03"))
    assert platform == stock_platform == "linux/arm64"
    subprocess.run(["docker", "run", "--pull=never", "--rm", "--network", "none", "--read-only",
                    "--entrypoint", "/bin/sh", worker, "-ec", "! command -v perl"], check=True)
    stock_worker = DockerWorker(stock, platform=platform)
    gcc = SUPPORT["versions"](stock_worker)
    assert gcc == SUPPORT["versions"](DockerWorker(worker, platform=platform))
    packet = campaign.git_packet(ROOT)
    entries = archive_entries(packet)
    stock_files = stock_result(stock_worker, entries, dict.fromkeys(tests, "SuccessExec"))
    with TemporaryDirectory(prefix="opencti-sync-cutover-") as work:
        root = Path(work).resolve()
        paths = root / "native-path"
        paths.mkdir()
        for name in ("docker", "python3"):
            binary = shutil.which(name)
            assert binary, name
            (paths / name).symlink_to(binary)
        env = {**os.environ, "PATH": str(paths), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        store = Store.create(root / "retained")
        old_run, failed = seed_failure(store, entries, worker, stock_worker, tests)
        before = Catalog(store)
        manifest = before.manifests[failed]
        stderr, = [item["sha256"] for item in manifest["entries"] if item["path"] == "compile.0.stderr"]
        diagnostic = store.read_object(stderr)
        assert MARKER in diagnostic
        spec, original = before.replay.bundle(failed, before.portable[failed])
        assert set(spec["phases"]) == {"compile"} and all(tree["id"] != "baseline" for tree in spec["trees"])
        original_journal = {path: sha256(path.read_bytes()) for path in (store.root / "journal").glob("*.json")}
        launcher, release, inventory = CUTOVER["install"](root, store, env)
        scheduled = CUTOVER["run_schedule"](release, root, store, worker, packet, env, campaign, module=module)
        verify_parity(store, scheduled["run_key"], stock_files, tests)
        browser_sessions, standalone = store.root / "debug-sessions", root / "standalone-sessions"
        cli, call = release / "tools/cti-session", CUTOVER["call"]
        try:
            session, saved, urls = CUTOVER["browser_review"](
                root, launcher, inventory, scheduled, old_run, failed, None, worker, env,
                tests=tests, artifact=Path(tests[0]).stem + ".err", tag="CompileErr",
            )
            assert saved == original
            replay(release, browser_sessions, session, diagnostic, env)
            bundle = root / "failure.zip"
            bundle.write_bytes(saved)
            opened = json.loads(call([cli, "--state-dir", standalone, "open", "--bundle", bundle, "--json", "--no-attach"],
                                     release, env))
            assert opened["readiness"]["replay_ready"] and opened["session_id"] != session
            replay(release, standalone, opened["session_id"], diagnostic, env)
        finally:
            for registry in (browser_sessions, standalone):
                for metadata in registry.glob("*/session.json"):
                    call([cli, "--state-dir", registry, "remove", metadata.parent.name], release, env)
        final = Catalog(store)
        assert final.manifests[failed] == manifest
        assert final.replay.bundle(failed, final.portable[failed])[1] == original
        assert all(sha256(path.read_bytes()) == digest for path, digest in original_journal.items())
        print(json.dumps({
            "campaign": campaign_name, "platform": platform, "input_git_revision": revision, "tests": tests,
            "classic_and_native_gcc": gcc, "case_selection_compile_arguments_and_verdicts_matched": True,
            "both_engines_reported_compile_err": True, "runtime_and_output_master_not_required": True,
            "native_daily_run": {"passed": len(tests), "duplicate_day_resumed": True},
            "inventory_cgi_endpoints_unserved": urls, "classic_inventory_absent_from_installed_campaign": True,
            "classic_reader_flags_rejected": True, "dashboard_results_and_submit_inventory_verified": True,
            "dashboard_and_standalone_replay": {"compile": 1, "diagnostic_reproduced": True},
            "original_journal_and_failure_bundle_preserved": True,
        }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
