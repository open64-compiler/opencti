"""Verify Classic cleanup and characterize launchers using disposable paths."""

import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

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


def executable(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def clearcase_launch(root):
    program = executable(root / "show arguments", """\
printf '%s\\000' "${WRKROOT-}" "${CTI_GROUPS-}"
for argument do printf '%s\\000' "$argument"; done
exit 7
""")
    cleartool = executable(root / "fixture cleartool", """\
[ "$#" = 4 ] && [ "$1" = setview ] && [ "$2" = -exec ] && [ "$4" = other ] || exit 80
[ "$SHELL" = /bin/sh ] || exit 81
exec "$SHELL" -c "$3"
""")
    argv = ["two words", "", "two 'single' quotes", '*', '$(printf replaced); | &', "last line\n"]
    assignments = ["WRKROOT=/fixture work/tree's", "CTI_GROUPS=/fixture groups/*"]
    expected = "\0".join([*(item.partition("=")[2] for item in assignments), *argv, ""])
    env = {**FIXTURE_ENV, "CTI_CLEARTOOL": str(cleartool), "SHELL": "/bin/false"}
    for launcher, view, changes in (
        (ROOT / "bin/inview.sh", "fixture",
         {"CLEARCASE_ROOT": "/virtual/with spaces/fixture/", "CTI_CLEARTOOL": str(root / "missing clearcase client")}),
        (ROOT / "dtm/bin/inview.sh", "other", {}),
    ):
        result = run([launcher, view, *assignments, program, *argv], cwd=root, env={**env, **changes})
        assert (result.returncode, result.stdout, result.stderr) == (7, expected, ""), result

    # Exercise the actual schedule command constructor with a disposable TM driver.
    home = root / "classic site"
    (home / "bin").mkdir(parents=True)
    (home / "bin/inview.sh").symlink_to(ROOT / "bin/inview.sh")
    shutil.copy2(program, home / "bin/TM.pl")
    invocation = runpy.run_path(str(ROOT / "bin/tm-schedule.py"))["invocation"]
    log = str(root / "schedule log")
    work = str(root / "schedule work")
    schedule = {"VIEW": "other", "DISTRIBUTED": "1", "ACTIONS": "run 'two words'", "WRKROOT": "site work root",
                "OPTIONS": "site options", "MACHINE": ""}
    command = invocation(schedule, {"home": str(home)}, SimpleNamespace(dryrun=False), work, log)
    result = run(["/bin/sh", "-c", command], cwd=root, env=env)
    assert result.returncode == 7, result
    args = Path(log + ".tmout").read_bytes().decode().split("\0")
    assert args == ["site work root", os.environ.get("CTI_GROUPS", ""), "-d", "-w", work,
                    "-l", log, "-f", "site options", "run", "two words", "-nomail", ""], args

    no_client = run([ROOT / "bin/inview.sh", "other", program],
                    env={**env, "CTI_CLEARTOOL": str(root / "missing clearcase client")})
    assert no_client.returncode == 127 and "cannot find ClearCase client" in no_client.stderr, no_client
    for invalid in (["other"], ["other", *assignments], ["-exec", program]):
        result = run([ROOT / "bin/inview.sh", *invalid], env=env)
        assert result.returncode == 1 and "Usage:" in result.stderr, result

    return {
        "same_view_preserves_arguments_environment_and_exit_status": True,
        "mock_setview_preserves_arguments_environment_and_exit_status": True,
        "classic_schedule_launches_stub_tm_in_requested_view": True,
        "missing_client_and_invalid_invocations_are_diagnosed": True,
    }


def load_daemon_launch(root):
    bin_dir = root / "fixture bin"
    bin_dir.mkdir()
    shutil.copy2(ROOT / "dtm/bin/osarch_exec.sh", bin_dir)
    dispatcher = bin_dir / "loadd"
    dispatcher.symlink_to("osarch_exec.sh")
    platform = os.uname()
    worker = bin_dir / f"loadd.{platform.sysname}.{platform.machine}"
    missing = run([dispatcher])
    assert missing.returncode == 127 and str(worker) in missing.stderr, missing
    worker.touch()
    blocked = run([dispatcher])
    assert blocked.returncode == 126 and str(worker) in blocked.stderr, blocked
    executable(worker, """\
printf '%s\\n' "$#"
for argument do printf '<%s>\\n' "$argument"; done
exit 9
""")
    env = {**FIXTURE_ENV, "PATH": str(bin_dir) + os.pathsep + FIXTURE_ENV["PATH"]}
    dispatch = run(["loadd", "two words", ""], env=env)
    assert (dispatch.returncode, dispatch.stdout, dispatch.stderr) == (9, "2\n<two words>\n<>\n", ""), dispatch
    no_args = run(["loadd"], env=env)
    assert (no_args.returncode, no_args.stdout, no_args.stderr) == (9, "0\n", ""), no_args

    executable(bin_dir / "uname", """\
case "$1" in
    -s) printf 'HP-UX\\n' ;;
    -m) printf '%s\\n' "$FIXTURE_ARCH" ;;
    *) exit 2 ;;
esac
""")
    for architecture, selected in (("9000/800", "PA_RISC"), ("ia64", "ia64"), ("x86_64", "x86_64")):
        expected = f"loadd.HP-UX.{selected}"
        shutil.copy2(worker, bin_dir / expected)
        result = run(["loadd"], env={**env, "FIXTURE_ARCH": architecture})
        assert (result.returncode, result.stdout, result.stderr) == (9, "0\n", ""), result
        (bin_dir / expected).unlink()

    executable(bin_dir / "uname", "exit 2\n")
    unknown = run(["loadd"], env=env)
    assert unknown.returncode == 1 and "Cannot determine" in unknown.stderr, unknown

    return {
        "missing_and_non_executable_variants_are_diagnosed": True,
        "loadd_alias_preserves_arguments_and_exit_status": True,
        "loadd_alias_passes_zero_arguments_when_none_are_supplied": True,
        "mock_hpux_dispatch_preserves_legacy_variant_mapping": True,
        "platform_detection_failure_is_diagnosed": True,
        "tracked_load_monitor_for_this_platform": (ROOT / "dtm/bin" / f"loadd.{platform.sysname}.{platform.machine}").is_file(),
    }


if __name__ == "__main__":
    with TemporaryDirectory(prefix="opencti-shell-audit-", dir="/tmp") as work:
        folder = Path(work).resolve()
        print(json.dumps({"platform": f"{os.uname().sysname}/{os.uname().machine}",
                          "host_cleanup": host_cleanup(folder),
                          "legacy_unit_launch": legacy_unit_launch(folder),
                          "clearcase_launch": clearcase_launch(folder),
                          "load_daemon_launch": load_daemon_launch(folder)}, indent=2))
