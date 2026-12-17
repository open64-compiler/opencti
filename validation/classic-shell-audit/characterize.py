"""Characterize Classic cleanup and launch risks using only disposable local paths."""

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
    scratch = root / "fake-host-tmp"
    scratch.mkdir()
    dtm = scratch / "dTM"
    dtm.mkdir()
    evidence = dtm / "captured-test.log"
    evidence.write_text("synthetic evidence")
    loose = scratch / "stale-file"
    loose.touch()
    outside = root / "outside"
    outside.write_text("outside the cleanup root")
    link = scratch / "stale-link"
    link.symlink_to(outside)
    live = scratch / "listen"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(live))
        for item in (evidence, loose, link, live):
            age(item)
        # Force Bash so the Classic options are understood. Never invoke with a host default.
        result = run(["/bin/bash", ROOT / "bin/CTItmpclean.sh", "-cutoff=1", "-cleandir=" + str(scratch)])
        assert result.returncode == 0, result.stderr
        observed = {
            "classic_dtm_directory_remains": dtm.is_dir(),
            "old_file_inside_dtm_deleted": not evidence.exists(),
            "old_regular_file_deleted": not loose.exists(),
            "old_link_deleted": not link.is_symlink(),
            "link_target_preserved": outside.read_text() == "outside the cleanup root",
            "socket_preserved": stat.S_ISSOCK(live.lstat().st_mode),
        }
        assert all(observed.values()), observed
        return observed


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

    unintended = root / "unintended"
    unintended.mkdir()
    launch_dir = unintended / "runner"
    launch_dir.mkdir()
    (unintended / "UTM").write_text("#!/bin/sh\nprintf 'unintended fixture driver\\n'\n")
    (unintended / "UTM").chmod(0o755)
    sources = root / "source tree"
    sources.mkdir()
    result = run(["/bin/sh", ROOT / "Scripts/drivers/legacyTmUnitDriver.sh", "Fixture/unit", sources], cwd=launch_dir)
    assert "unintended fixture driver" in result.stdout, (result.stdout, result.stderr)
    observed = {
        "clearcase_same_view_splits_one_argument": True,
        "architecture_wrapper_preserves_explicit_argument": True,
        "architecture_wrapper_supplies_empty_argument_on_no_arguments": True,
        "legacy_unit_driver_runs_wrong_fixture_after_failed_cd": True,
        "tracked_load_monitor_for_this_platform": (ROOT / "dtm/bin" / f"loadd.{platform.sysname}.{platform.machine}").is_file(),
    }
    return observed


if __name__ == "__main__":
    with TemporaryDirectory(prefix="opencti-shell-audit-", dir="/tmp") as work:
        folder = Path(work).resolve()
        print(json.dumps({"platform": f"{os.uname().sysname}/{os.uname().machine}",
                          "host_cleanup": host_cleanup(folder),
                          "worker_launch": worker_launch(folder)}, indent=2))
