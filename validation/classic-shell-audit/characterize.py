"""Verify Classic cleanup and characterize launchers using disposable paths."""

import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ENV = {"PATH": os.defpath, "LC_ALL": "C"}


def run(args, **options):
    options.setdefault("env", FIXTURE_ENV)
    return subprocess.run(args, text=True, capture_output=True, timeout=10, **options)


def age(path):
    moment = time.time() - 4 * 86_400
    os.utime(path, (moment, moment), follow_symlinks=False)


def host_cleanup(root):
    scratch = root / "fake host tmp"
    scratch.mkdir()
    dtm = scratch / "dTM"
    nested = scratch / "archive" / "dTM"
    outside = root / "outside"
    outside.mkdir()
    paths = [dtm / "retained case", nested, outside]
    for directory in paths:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "captured-test.log").write_text("synthetic evidence")
        (directory / "expired-empty").mkdir()
        for item in directory.iterdir():
            age(item)
        age(directory)
    age(dtm)
    empty_dtm = scratch / "idle archive" / "dTM"
    empty_dtm.mkdir(parents=True)
    age(empty_dtm)
    protected_link = scratch / "linked" / "dTM"
    protected_link.parent.mkdir()
    protected_link.symlink_to(outside)
    age(protected_link)
    alias = scratch / "dtm-alias"
    alias.symlink_to(dtm)

    expired = scratch / "stale queue" / "child\nbatch"
    expired.mkdir(parents=True)
    (expired / "stale-file").touch()
    for item in (expired / "stale-file", expired, expired.parent):
        age(item)
    loose = scratch / "loose"
    loose.touch()
    fresh = scratch / "fresh"
    fresh.touch()
    link = scratch / "stale-link"
    link.symlink_to(outside)
    marker = scratch / ".ctitmpcleanmarker"
    marker.symlink_to(paths[0] / "captured-test.log")
    live = scratch / "listen"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(live))
        for item in (loose, link, live):
            age(item)
        sweeper = ROOT / "bin/CTItmpclean.sh"
        # Use an explicit scratch root for every invocation.
        dry = run([sweeper, "-dryrun", "-cutoff=1", "-cleandir=" + str(scratch)])
        assert dry.returncode == 0 and loose.is_file() and expired.is_dir(), (dry.stdout, dry.stderr)
        assert "./loose" in dry.stdout and "./dTM/" not in dry.stdout, dry.stdout
        for directory in (dtm, alias / "retained case"):
            result = run([sweeper, "-cutoff=1", "-cleandir=" + str(directory)])
            assert result.returncode == 0, result.stderr
        assert (paths[0] / "captured-test.log").is_file()
        assert not (paths[0] / ".ctitmpcleanmarker").exists()

        result = run([sweeper, "-cutoff=1", "-cleandir=" + str(scratch)])
        assert result.returncode == 0, result.stderr
        observed = {
            "top_level_and_nested_dtm_evidence_preserved": all(
                (directory / "captured-test.log").read_text() == "synthetic evidence"
                and (directory / "expired-empty").is_dir() for directory in paths
            ),
            "empty_dtm_directory_preserved": empty_dtm.is_dir(),
            "named_dtm_link_preserved": protected_link.is_symlink(),
            "outside_marker_link_does_not_overwrite_evidence": not marker.is_symlink() and marker.is_file(),
            "explicit_dtm_roots_skipped": True,
            "dry_run_shows_only_unprotected_removals": True,
            "old_regular_file_deleted": not loose.exists(),
            "old_link_deleted": not link.is_symlink(),
            "fresh_file_preserved": fresh.is_file(),
            "old_directories_with_spaces_and_newlines_removed": not expired.parent.exists(),
            "socket_preserved": stat.S_ISSOCK(live.lstat().st_mode),
        }
        assert all(observed.values()), observed
        return observed


def legacy_unit_launch(root):
    launcher = ROOT / "Scripts/drivers/legacyTmUnitDriver.sh"
    unintended = root / "unintended"
    unintended.mkdir()
    launch_dir = unintended / "runner"
    launch_dir.mkdir()
    wrong = unintended / "UTM"
    wrong.write_text("#!/bin/sh\nprintf 'unintended fixture driver\\n'\n")
    wrong.chmod(0o755)

    blocked = root / "blocked"
    blocked.mkdir(mode=0o600)
    try:
        assert blocked.is_dir() and not os.access(blocked, os.X_OK)
        rejected = run([launcher, "Fixture/unit", blocked], cwd=launch_dir)
        assert rejected.returncode == 2 and rejected.stdout == "", (rejected.stdout, rejected.stderr)
    finally:
        blocked.chmod(0o700)

    workspace = root / "intended tree"
    sources = workspace / "source directory"
    sources.mkdir(parents=True)
    intended = workspace / "UTM"
    intended.write_text("#!/bin/sh\nprintf 'intended driver: %s\\n' \"$1\"\nexit 7\n")
    intended.chmod(0o755)
    result = run([launcher, "Fixture/unit", sources], cwd=launch_dir)
    assert (result.returncode, result.stdout) == (7, "intended driver: run\n"), (result.stdout, result.stderr)
    return {"failed_cd_returns_error_without_running_driver": True, "source_path_with_spaces_runs_intended_driver": True,
            "driver_exit_status_preserved": True}


def worker_launch(root):
    program = root / "show-arguments"
    program.write_text("#!/bin/sh\nfor argument do printf '<%s>\\n' \"$argument\"; done\n")
    program.chmod(0o755)
    env = {**FIXTURE_ENV, "CLEARCASE_ROOT": "/virtual/views/fixture"}
    view = run(["/bin/bash", ROOT / "bin/inview.sh", "fixture", program, "two words"], env=env)
    assert view.returncode == 0 and view.stdout.splitlines() == ["<two>", "<words>"], (view.stdout, view.stderr)

    dispatcher = root / "fixture-loadd"
    shutil.copy2(ROOT / "dtm/bin/osarch_exec.sh", dispatcher)
    platform = os.uname()
    worker = root / f"{dispatcher.name}.{platform.sysname}.{platform.machine}"
    shutil.copy2(program, worker)
    dispatch = run([dispatcher, "two words"])
    assert (dispatch.returncode, dispatch.stdout) == (0, "<two words>\n"), (dispatch.stdout, dispatch.stderr)
    no_args = run([dispatcher])
    assert (no_args.returncode, no_args.stdout) == (0, "<>\n"), (no_args.stdout, no_args.stderr)

    observed = {
        "clearcase_same_view_splits_one_argument": True,
        "architecture_wrapper_preserves_explicit_argument": True,
        "architecture_wrapper_supplies_empty_argument_on_no_arguments": True,
        "tracked_load_monitor_for_this_platform": (ROOT / "dtm/bin" / f"loadd.{platform.sysname}.{platform.machine}").is_file(),
    }
    return observed


if __name__ == "__main__":
    with TemporaryDirectory(prefix="opencti-shell-audit-", dir="/tmp") as work:
        folder = Path(work).resolve()
        print(json.dumps({"platform": f"{os.uname().sysname}/{os.uname().machine}",
                          "host_cleanup": host_cleanup(folder),
                          "legacy_unit_launch": legacy_unit_launch(folder),
                          "worker_launch": worker_launch(folder)}, indent=2))
