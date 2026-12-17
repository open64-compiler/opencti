"""Verify the five Classic meta-driver workspace entry points."""

import argparse
import json
import os
import shlex
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup
from immediate_hooks import write_hook


APP_NAME = "DebugCase[1]"
APP = f"Applications/{APP_NAME}"
ENV_VALUE = 'quote "and apostrophe\'", literal $HOME and `backtick`\nsecond line\n'
SCRATCH = {"DTM_USE_REAL_WORKDIR": "false"}


def debug_launcher(root, home, *, meta):
    unit = root / "groups" / APP
    (unit / "Src").mkdir(parents=True)
    (root / "home").mkdir()
    (unit.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
    (unit / "Src/Makefile").write_text(
        ".PHONY: compile validate\ncompile:\n\t@:\nvalidate:\n\t@echo debug-mismatch > compare.results\n"
    )
    pre = write_hook(root, home, "observe-debug-meta", 'echo "meta hook" > "$TEST_WORK_DIR/meta-hook"\n')
    setup = write_hook(root, home, "observe-debug-env", 'printf "%s" "$DEBUG_FIXTURE" > "$2/env-observed"\n')
    (unit / "tmconfig").write_text(
        option("PRE_RUN_HOOKS", pre) + option("APPLICATION_SETUP_HOOKS", setup)
    )
    setting = "CTI_DEBUG_META_DRIVER" if meta else "CTI_DEBUG_UNIT_DRIVER"
    collection = root / "original collection"
    original_log = collection / "saved.opt.collect/earlier.log"
    original_log.parent.mkdir(parents=True)
    original_log.write_text("earlier campaign log\n")
    saved, log = run_driver(
        root, home, APP, "saved", collection, overrides={setting: "true", "DEBUG_FIXTURE": ENV_VALUE},
    )
    assert (saved / "TMmsgs/result.1").is_file(), log
    assert (saved / "TMmsgs/result.1").read_text() == f"UNIT {APP} DebugDriverRun\n", log
    parent = saved / "Applications"
    launcher = parent / f"debug{'meta' if meta else ''}driver.{APP_NAME}.sh"
    env = parent / f"{APP_NAME}.env"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    original = parent / APP_NAME
    original.mkdir(exist_ok=True)
    (original / "original-output").write_text("earlier evidence\n")

    copied = root / "debug kit copy"
    copied.mkdir()
    for item in (env, launcher):
        shutil.copy2(item, copied)
    for attempt in range(1, 3):
        result = subprocess.run([copied / launcher.name], cwd=root, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result
        debug_work = Path(result.stdout.split("Classic debug workspace: ", 1)[1].splitlines()[0])
        assert debug_work.parent == copied
        assert len(list(copied.glob(".cti-debug.*"))) == attempt
        assert (debug_work / APP / "env-observed").read_bytes() == ENV_VALUE.encode()
        assert (debug_work / APP / "compare.results").read_text() == "debug-mismatch\n"
        assert verdict(debug_work, APP, APP_NAME) == "DiffPgmOut"
        assert (debug_work / "meta-hook").is_file() == meta
        messages = debug_work / ("TMmsgs/result.1" if meta else "driver.cmsgs")
        assert messages.read_text() == f"{APP} DiffPgmOut\n"
        assert (original / "original-output").read_text() == "earlier evidence\n"
        assert not (original / "compare.results").exists()
        assert list(original_log.parent.iterdir()) == [original_log]
        assert original_log.read_text() == "earlier campaign log\n"
        private_logs = list((debug_work / "collection").glob("*.log"))
        assert len(private_logs) == 1 and "REVISION=fixture-v1" in private_logs[0].read_text()
    return "replayed twice with exact saved environment and private workspaces and collection logs"


def enumeration(root, home):
    unit_name = "ScriptSuites/Empty"
    unit = root / "groups" / unit_name
    (unit / "Src").mkdir(parents=True)
    (root / "home").mkdir()
    collector = write_hook(root, home, "collect-empty", 'test -d "$1"\n')
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n" + option("SCRIPT_TEST_COLLECTION_HOOK", collector)
    )
    neighbor = root / "saved1/TMmsgs/enumfile.1"
    neighbor.parent.mkdir(parents=True)
    neighbor.write_text("earlier enumeration\n")
    os.utime(neighbor, (1_000_000, 1_000_000))
    before = neighbor.stat().st_mtime_ns
    saved, log = run_driver(root, home, unit_name, "saved[1]", expected_status=1)
    marker = saved / "TMmsgs/enumfile.1"
    assert marker.is_file() and marker.read_bytes() == b"", log
    assert neighbor.stat().st_mtime_ns == before and neighbor.read_text() == "earlier enumeration\n"
    return "empty script selection wrote its literal marker and preserved the neighboring enumeration"


def collect_scratch(root, home, target, *, failure=None):
    unit = regression_setup(root, ["first"])
    (unit / "Masters/first.out").write_text("different baseline\n")
    sibling_path = "TMmsgs" if target == "messages" else REGRESSION
    hook = write_hook(root, home, "isolate-collection", f'''\
sibling="$(dirname "$SAVED_TEST_WORK_DIR")/saved1/{sibling_path}"
mkdir -p "$sibling"
printf 'older evidence\\n' > "$sibling/original"
printf '%s\\n' "$TEST_WORK_DIR" > "$2/worker-root"
printf 'original input\\n' > "$2/input [arm64]"
ln -s 'input [arm64]' "$2/input-link"
''')
    (unit / "tmconfig").write_text(option("PRE_RUN_HOOKS", hook))
    overrides = SCRATCH
    if failure == "disk_pressure":
        overrides = {**SCRATCH, "CTI_DEBUG_CPIO_FAIL_WORKDIR": REGRESSION,
                     "CTI_DEBUG_CPIO_FAIL_NOSPACE": REGRESSION}
    elif failure:
        tools = root / "tools"
        tools.mkdir()
        real_cpio = shutil.which("cpio")
        assert real_cpio is not None
        cpio = tools / "cpio"
        cpio.write_text(
            '#!/bin/sh\ncase "$2" in */TMmsgs) exit 7;; esac\n'
            f'exec {shlex.quote(real_cpio)} "$@"\n'
        )
        cpio.chmod(0o755)
        df = tools / "df"
        df_body = "printf 'fixture 100 100 0 100%% /\\n'\nexit 2\n" if failure == "df_exit" else (
            "printf 'missing numeric fields\\n'\n"
        )
        df.write_text("#!/bin/sh\n" + df_body)
        df.chmod(0o755)
        overrides = {**SCRATCH, "PATH": f"{tools}:{os.environ['PATH']}", "CTI_DF": str(df)}
    saved, log = run_driver(root, home, REGRESSION, "saved[1]", overrides=overrides)
    workspace = saved / REGRESSION
    assert (saved / "TMmsgs/result.1").is_file(), log
    if failure is None:
        expected = f"{REGRESSION}/first.c DiffPgmOut\n"
    else:
        copy_result = "CopyFailNoDisk" if failure == "disk_pressure" else "CopyFailUnknown"
        expected = f"UNIT {REGRESSION} {copy_result}\n"
    assert (saved / "TMmsgs/result.1").read_text() == expected, log
    assert verdict(saved, REGRESSION, "first") == "DiffPgmOut"
    neighbor = root / "saved1" / sibling_path
    assert list(neighbor.iterdir()) == [neighbor / "original"], log
    assert (neighbor / "original").read_text() == "older evidence\n"
    assert (workspace / "input-link").is_symlink()
    assert (workspace / "input-link").read_text() == "original input\n"
    worker = Path((workspace / "worker-root").read_text().strip())
    if failure:
        assert worker.is_dir() and f"retained worker scratch after incomplete collection: {worker}" in log, log
        assert (worker / REGRESSION / "first.out").read_bytes() == (workspace / "first.out").read_bytes()
    else:
        assert not worker.exists(), log
    copied = root / "copied-runtime"
    shutil.copytree(workspace, copied, symlinks=True)
    result = subprocess.run(["./first.run.sh"], cwd=copied, capture_output=True, timeout=15)
    assert result.returncode == 0, result
    assert (copied / "first.out").read_bytes() == (workspace / "first.out").read_bytes() == b"ran test\n"
    assert (copied / "input-link").read_bytes() == b"original input\n"
    if failure == "disk_pressure":
        return "injected disk pressure retained both scratch and already published evidence"
    if failure:
        assert "disk-space probe" in log, log
        return "CopyFailUnknown kept artifact collection and replay available and reported the retained scratch path"
    return f"collected {target} in the exact saved workspace and replayed the failure from a copy"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    home = args.classic_home
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-meta-workspace-", dir="/tmp") as scratch:
        root = Path(scratch)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "meta_debug": debug_launcher(root / "meta-debug", home, meta=True),
            "unit_debug": debug_launcher(root / "unit-debug", home, meta=False),
            "empty_enumeration": enumeration(root / "enumeration", home),
            "scratch_messages": collect_scratch(root / "messages", home, "messages"),
            "scratch_artifacts": collect_scratch(root / "artifacts", home, "artifacts"),
            "partial_collection": collect_scratch(root / "partial", home, "artifacts", failure="disk_pressure"),
            "failed_disk_probe": collect_scratch(root / "df-exit", home, "messages", failure="df_exit"),
            "unreadable_disk_probe": collect_scratch(root / "df-malformed", home, "messages", failure="df_malformed"),
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
