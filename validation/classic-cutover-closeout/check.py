"""Rehearse a native release cutover and rollback using one disposable store."""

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

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PREVIOUS = "9fe9a5d700dc99f7798d70cb5979ad2a06fbe099"
sys.path.insert(0, str(ROOT))

from cti.catalog import Catalog
from cti.store import Store, sha256

RELEASE = runpy.run_path(str(ROOT / "validation/perl-free/build_release.py"))
QUALIFICATION = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))


def package_previous(root, archive):
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", ROOT, root], check=True)
    subprocess.run(["git", "-C", root, "update-ref", "HEAD", PREVIOUS], check=True)
    # Use the old builder's source directories. The current release no longer
    # includes the CGI adapter that supplied the previous version's file reader.
    paths = ["bin/TM.py", "cti", "cti_regression", "lib", "web", "conf", "tools", "doc/guide",
             "validation/h20-pilot", "validation/perl-free", "validation/test-launch"]
    source = subprocess.check_output(["git", "-C", root, "archive", PREVIOUS, "--", *paths])
    subprocess.run(["tar", "-xf", "-", "-C", root], input=source, check=True)
    subprocess.run([sys.executable, "-B", root / "validation/perl-free/build_release.py", "--output", archive],
                   cwd=root, stdout=subprocess.PIPE, check=True)


def fingerprints(state):
    paths = (state / "head.json", *(state / "journal").glob("*.json"),
             *(path for path in (state / "objects").rglob("*") if path.is_file()))
    return {path.relative_to(state).as_posix(): sha256(path.read_bytes()) for path in paths}


def activate(root, release, state, attempts, env):
    QUALIFICATION["call"](
        [sys.executable, "-B", ROOT / "tools/setup-opencti", "--checkout", release,
         "--install-dir", root, "--state-dir", state, "--port", "0"],
        root.parent, env,
    )
    launcher = root / "start-dashboard"
    assert repr(str(release)) in launcher.read_text(), "The active launcher did not switch to the selected release"
    panels = root / "dashboard.log"
    with panels.open("wb") as log:
        service = subprocess.Popen([str(launcher)], cwd=root, env=env, stdout=log, stderr=log)
    try:
        for _ in range(160):
            output = panels.read_text()
            if match := re.search(r"OpenCTI listening on http://127\.0\.0\.1:(\d+)", output):
                port = int(match[1])
                break
            if service.poll() is not None:
                raise AssertionError(output)
            time.sleep(.05)
        else:
            raise AssertionError(panels.read_text())
        request = QUALIFICATION["request"]
        for page in ("/launch", "/run-matrix"):
            assert request(port, "GET", page)[0] == 200, page
        bundles = {}
        for identifier in attempts:
            status, encoded = request(port, "GET", f"/v1/attempts/{identifier}/baseline")
            assert status == 200
            original = json.loads(encoded)["data"]["original"]
            assert original["sha256"] == sha256(b"intentional local release replay mismatch\n")
            status, bundle = request(port, "GET", f"/v1/attempts/{identifier}/session-bundle")
            assert status == 200 and bundle.startswith(b"PK")
            bundles[identifier] = bundle
        return bundles
    finally:
        if service.poll() is None:
            service.terminate()
        service.wait(timeout=15)


def replay_restored(root, release, bundle, env):
    bundle_path = root / "retained.zip"
    bundle_path.write_bytes(bundle)
    cli = [release / "tools/cti-session", "--state-dir", root / "restored-sessions"]
    call = QUALIFICATION["call"]
    session = json.loads(call([*cli, "open", "--bundle", bundle_path, "--json", "--no-attach"], release, env))
    assert session["readiness"]["replay_ready"]
    sid = session["session_id"]
    try:
        for phase, expected in (("compile", 0), ("run", 0), ("compare", 1)):
            call([*cli, "phase", sid, phase], release, env, code=expected)
    finally:
        call([*cli, "remove", sid], release, env)


def main():
    stock, platform = QUALIFICATION["inspect"](os.environ.get("CTI_CLASSIC_CUTOVER_STOCK", "opencti:phase0-legacy-ft01-ft03"))
    native, target = QUALIFICATION["inspect"](os.environ.get("CTI_CLASSIC_CUTOVER_NATIVE", "opencti:b06-regression"))
    assert platform == target == "linux/arm64"
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "/bin/sh",
                    native, "-ec", "! command -v perl"], check=True)
    with TemporaryDirectory(prefix="opencti-cutover-closeout-") as directory:
        root = Path(directory).resolve()
        previous, candidate = root / "previous.tar.gz", root / "candidate.tar.gz"
        package_previous(root / "previous-source", previous)
        RELEASE["package"](ROOT, candidate)
        state = root / "shared-store"
        inputs = QUALIFICATION["packet"](PREVIOUS)
        stock_parity = QUALIFICATION["parity"](root, inputs, stock, native, platform)
        before, after = root / "before", root / "after"
        before.mkdir()
        after.mkdir()
        old_run = QUALIFICATION["packaged"](before, inputs, previous, native, state=state)
        old_package, = (before / "installed/releases").iterdir()
        env = {**os.environ, "PATH": str(before / "path")}
        assert not shutil.which("perl", path=env["PATH"])
        store = Store(state)
        old_attempt, = Catalog(store).items["attempt"]
        active = root / "active"
        activate(active, old_package, state, [old_attempt], env)

        new_run = QUALIFICATION["packaged"](after, inputs, candidate, native, state=state)
        new_package, = (after / "installed/releases").iterdir()
        new_attempt, = Catalog(store).items["attempt"].keys() - {old_attempt}
        before_rollback = fingerprints(state)
        activate(active, new_package, state, [old_attempt, new_attempt], env)
        bundles = activate(active, old_package, state, [old_attempt, new_attempt], env)
        replay_restored(root, old_package, bundles[new_attempt], env)
        assert fingerprints(state) == before_rollback
        print(json.dumps({
            "platform": platform,
            "rollback_source_revision": PREVIOUS[:7],
            "campaign_parity": {
                "gcc": stock_parity["gcc"],
                "cases": {
                    test: {"verdict": entry["verdict"], "baseline_sha256": entry["baseline_sha256"]}
                    for test, entry in stock_parity["legacy_and_native_cases"].items()
                },
            },
            "offline_checksum_verified_for_both_releases": all(
                run["checksum_rejection"] for run in (old_run, new_run)),
            "controller_perl_on_path": False,
            "worker_perl_on_path": False,
            "both_packages_submitted_and_replayed": [run["collected_verdict"] for run in (old_run, new_run)],
            "active_launcher_sequence": ["previous", "candidate", "previous"],
            "candidate_failure_replayed_after_rollback": {"compile": 0, "run": 0, "compare": 1},
            "journal_head_and_retained_objects_unchanged_by_switch_and_rollback": True,
        }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
