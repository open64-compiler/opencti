"""Verify the installed two-case LNO campaign and an archived failure without Classic paths."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.catalog import Catalog
from cti.native_catalog import NATIVE_OPTIONS, prepare, resolve_plan, retained_plan
from cti.native_harness import execute
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, sha256
from cti_regression import native_lno_schedule
from cti_regression.native_lno_schedule import CASES, NAME, REVISION, UNIT, git_packet

PACKAGE = runpy.run_path(str(ROOT / "validation/perl-free/build_release.py"))["package"]
SUPPORT = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))
call, request = SUPPORT["call"], SUPPORT["request"]
TESTS = [f"{UNIT}/{case}.c" for case in CASES]
FIRST = CASES[0]
MASTER = f"groups/{UNIT}/Masters/{FIRST}.out"


def seed_failure(store, entries, image):
    # Simulate a wrong-code result with a scratch source. Preserve the approved Git master.
    source = f"groups/{UNIT}/Src/{FIRST}.c"
    old = entries[source]
    expected = b'b[6]);'
    assert old.data.count(expected) == 1
    changed = {**entries, source: Entry(old.mode, old.data.replace(expected, b'b[6] + 100);'))}
    plan = resolve_plan(store, pack(changed), image, native_only=True)
    prepared = prepare(store, plan["id"], "pre-cutover-failure")
    complete = execute(store, prepared["run_key"])
    assert complete["totals"] == [2, 1, 1], complete
    failed, = [row for row in complete["attempts"] if row["tag"] == "DiffPgmOut"]
    assert failed["test"] == TESTS[0]
    return prepared["run_id"], failed["id"]


def install(root, store, env):
    archive = root / "native.tar.gz"
    PACKAGE(ROOT, archive)
    prefix = root / "install"
    call([sys.executable, "-B", ROOT / "tools/setup-opencti", "--install-dir", prefix, "--state-dir", store.root,
          "--archive", archive, "--sha256", sha256(archive.read_bytes()), "--port", "0"], root, env)
    archive.unlink()
    release, = (prefix / "releases").iterdir()
    inventory = json.loads((ROOT / "validation/classic-cutover-closeout/inventory.json").read_bytes())
    classic = [path for paths in inventory["production_paths_by_family"].values() for path in paths]
    assert classic and all(not (release / path).exists() for path in classic)
    assert not any((release / path).exists() for path in (".git", "cti_regression/cti_regression.sched",
                                                         "cti_regression/cti_regression.opt", "cti_groups"))
    return prefix / "start-dashboard", release, inventory


def run_schedule(release, root, store, image, packet, env, campaign=native_lno_schedule):
    saved = release / campaign.RELEASE_PACKET
    tests = [f"{campaign.UNIT}/{case}.c" for case in campaign.CASES]
    assert saved.read_bytes() == packet
    schedule = root / "daily.json"
    # Choose a timezone where the local date cannot roll over during the test.
    zone = "Etc/GMT+12" if time.gmtime().tm_hour >= 23 else "UTC"
    call([sys.executable, "-B", "-m", campaign.__name__, "--state-dir", store.root, "--image", image,
          "--timezone", zone, "--at", "00:00", "--config", schedule], release, env)
    assert schedule.stat().st_mode & 0o777 == 0o600
    cli = [sys.executable, "-B", "-m", "cti.schedule", "--state-dir", store.root, "--config", schedule]
    preview, = json.loads(call([*cli, "preview"], release, env))["schedules"]
    assert preview["name"] == campaign.NAME and preview["tests"] == tests and preview["state"] is None
    plan = retained_plan(store, preview["plan"])
    assert plan["options_reader"] == NATIVE_OPTIONS and plan["image_id"] == image
    assert store.read_object(plan["inputs_sha256"]) == packet
    for setting in ("--trusted-legacy-options", "--stock-defaults"):
        rejected = subprocess.run([sys.executable, "-B", "-m", "cti.native_catalog", "--state-dir", store.root,
                                   "resolve", "--archive", saved, "--image", image, setting], cwd=release, env=env,
                                  capture_output=True, timeout=20)
        assert rejected.returncode == 2, rejected.stderr
        assert json.loads(rejected.stderr)["error"]["code"] == "legacy_options_unavailable", rejected.stderr
    done, = json.loads(call([*cli, "run-due"], release, env))["schedules"]
    assert done["state"] == "completed" and done["totals"] == [len(tests), len(tests), 0]
    head = (store.root / "head.json").read_bytes()
    repeated, = json.loads(call([*cli, "run-due"], release, env))["schedules"]
    assert repeated == done and (store.root / "head.json").read_bytes() == head
    return done


def browser_review(root, launcher, inventory, scheduled, failure_run, failed, baseline, image, env, *,
                   tests=TESTS, artifact=FIRST + ".out", tag="DiffPgmOut"):
    log = root / "dashboard.log"
    with log.open("wb") as output:
        service = subprocess.Popen([str(launcher)], cwd=root, env=env, stdout=output, stderr=output)
    try:
        for _ in range(200):
            if match := re.search(r"OpenCTI listening on http://127\.0\.0\.1:(\d+)", log.read_text()):
                port = int(match[1])
                break
            if service.poll() is not None:
                raise AssertionError(log.read_text())
            time.sleep(.05)
        else:
            raise AssertionError(log.read_text())
        cgi = {Path(path).name for path in inventory["cgi_static_references"]}
        assert cgi
        for prefix in ("/cgi-bin/", "/CTI/cgi-bin/"):
            for endpoint in sorted(cgi):
                assert request(port, "GET", prefix + quote(endpoint))[0] == 404, endpoint
        response = call(["node", HERE / "browser.cjs", f"http://127.0.0.1:{port}", scheduled["dashboard_path"],
                         f"/?run={failure_run}", failed, sha256(baseline) if baseline is not None else "", image,
                         artifact, tag, *tests], ROOT, os.environ)
        receipt = json.loads(response)
        code, bundle = request(port, "GET", receipt["bundle"])
        assert code == 200 and sha256(bundle) == receipt["digest"]
        return receipt["session"], bundle, len(cgi)
    finally:
        if service.poll() is None:
            service.terminate()
        service.wait(timeout=15)


def replay(release, registry, session, baseline, env):
    cli = [release / "tools/cti-session", "--state-dir", registry]
    try:
        for phase, status in (("compile", 0), ("run", 0), ("compare", 1)):
            call([*cli, "phase", session, phase], release, env, code=status)
        command = [*cli, "exec", session, "--", "/bin/cat"]
        assert call([*command, FIRST + ".out.master"], release, env) == baseline
        assert call([*command, FIRST + ".out"], release, env).strip() == b"103"
    finally:
        call([*cli, "remove", session], release, env)


def main():
    worker, platform = SUPPORT["inspect"](os.environ.get("CTI_LNO_NATIVE_IMAGE", "opencti:b06-regression"))
    stock, stock_platform = SUPPORT["inspect"](os.environ.get("CTI_LNO_STOCK_IMAGE", "opencti:phase0-legacy-ft01-ft03"))
    assert platform == stock_platform == "linux/arm64"
    subprocess.run(["docker", "run", "--pull=never", "--rm", "--network", "none", "--read-only",
                    "--entrypoint", "/bin/sh", worker, "-ec", "! command -v perl"], check=True)
    packet = git_packet(ROOT)
    entries = archive_entries(packet)
    baseline = entries[MASTER].data
    with TemporaryDirectory(prefix="opencti-lno-cutover-") as temporary:
        root = Path(temporary).resolve()
        parity = SUPPORT["parity"](root, entries, stock, worker, platform)
        paths = root / "native-path"
        paths.mkdir()
        for name in ("docker", "python3"):
            target = shutil.which(name)
            assert target, name
            (paths / name).symlink_to(target)
        env = {**os.environ, "PATH": str(paths), "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        assert all(shutil.which(name, path=env["PATH"]) is None for name in ("perl", "git", "httpd"))
        store = Store.create(root / "retained")
        failure_run, failed = seed_failure(store, entries, worker)
        captured = Catalog(store)
        pre_cutover_journal = {path: sha256(path.read_bytes()) for path in (store.root / "journal").glob("*.json")}
        manifest = captured.manifests[failed]
        spec, old_bundle = captured.replay.bundle(failed, captured.portable[failed])
        assert spec["image"]["id"] == worker
        launcher, release, inventory = install(root, store, env)
        scheduled = run_schedule(release, root, store, worker, packet, env)
        browser_sessions, standalone = store.root / "debug-sessions", root / "standalone-sessions"
        cli = release / "tools/cti-session"
        try:
            session, bundle, urls = browser_review(root, launcher, inventory, scheduled, failure_run, failed,
                                                    baseline, worker, env)
            assert bundle == old_bundle
            replay(release, browser_sessions, session, baseline, env)
            bundle_path = root / "retained.zip"
            bundle_path.write_bytes(bundle)
            opened = json.loads(call([cli, "--state-dir", standalone, "open", "--bundle", bundle_path,
                                     "--json", "--no-attach"], release, env))
            assert opened["readiness"]["replay_ready"] and opened["session_id"] != session
            replay(release, standalone, opened["session_id"], baseline, env)
        finally:
            for registry in (browser_sessions, standalone):
                for metadata in registry.glob("*/session.json"):
                    call([cli, "--state-dir", registry, "remove", metadata.parent.name], release, env)
        final = Catalog(store)
        assert final.manifests[failed] == manifest
        assert final.replay.bundle(failed, final.portable[failed])[1] == old_bundle
        assert all(sha256(path.read_bytes()) == digest for path, digest in pre_cutover_journal.items())
        print(json.dumps({
            "campaign": NAME, "platform": platform, "input_git_revision": REVISION, "tests": TESTS,
            "classic_and_native_parity": {"gcc": parity["gcc"], "commands_outputs_verdicts_and_masters": True},
            "native_daily_run": {"passed": 2, "duplicate_day_resumed": True},
            "inventory_cgi_endpoints_unserved": urls, "classic_inventory_absent_from_installed_campaign": True,
            "classic_reader_flags_rejected": True, "runtime_requires_no_git_perl_or_web_server": True,
            "dashboard_results_and_submit_inventory_verified": True,
            "pre_cutover_failure": "DiffPgmOut", "original_baseline_sha256": sha256(baseline),
            "dashboard_and_standalone_replay": {"compile": 0, "run": 0, "compare": 1},
            "original_journal_and_failure_bundle_preserved": True,
        }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
