"""Exercise the immediate hook paths through a configured Classic TM."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup


APPLICATION = "Applications/SetupHooks"
APPLICATION_NAME = "SetupHooks"
SCRATCH = {"DTM_USE_REAL_WORKDIR": "false"}


def write_hook(root, home, name, body):
    path = root / f"{name}.sh"
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o755)
    return os.path.relpath(path, home / "Scripts/utils")


def regression_hook(root, home, name, *, finish=""):
    return write_hook(
        root, home, name,
        f'[ "$#" -eq 3 ]\n[ "$1" = "{REGRESSION}" ]\n'
        '[ -d "$2" ]\n[ "$(dirname "$3")" = "$TEST_WORK_DIR/TMmsgs" ]\n'
        f'printf "%s\\n" "{name}" >> "$3"\n{finish}\n',
    )


def pre_run(root, home):
    unit = regression_setup(root, ["first", "second"])
    first = regression_hook(root, home, "prepare")
    last = regression_hook(root, home, "finish")
    interrupted = regression_hook(root, home, "interrupted", finish='kill -TERM "$$"')
    (unit / "tmconfig").write_text(option("PRE_RUN_HOOKS", first, interrupted, last))
    saved, log = run_driver(root, home, REGRESSION, "interrupted", overrides=SCRATCH)
    assert (saved / "TMmsgs/result.1").read_text() == f"UNIT {REGRESSION} PreRunHookError\n", log
    assert "PRE_RUN_HOOKS" in log and "terminated by signal 15" in log, log
    assert (saved / "TMmsgs/run.1.Pre").read_text() == "prepare\ninterrupted\nfinish\n"
    assert not list((saved / REGRESSION).glob("*.compile.sh"))
    assert not list((saved / REGRESSION).glob("*.out"))

    (unit / "tmconfig").write_text(f'PRE_RUN_HOOKS="\t{first}\t  {last}"\n')
    passed, log = run_driver(root, home, REGRESSION, "prepared", overrides=SCRATCH)
    assert verdict(passed, REGRESSION, "first") == "SuccessExec", log
    assert verdict(passed, REGRESSION, "second") == "SuccessExec", log
    assert (passed / "TMmsgs/run.1.Pre").read_text() == "prepare\nfinish\n"
    assert (saved / "TMmsgs/run.1.Pre").read_text() == "prepare\ninterrupted\nfinish\n"
    return {
        "signal_15": "PreRunHookError for both enumerated cases before compilation",
        "ordered_logs": "retained before and after the signalled hook",
        "success": "both cases report SuccessExec",
    }


def post_run(root, home):
    unit = regression_setup(root, ["first", "second"])
    (unit / "Masters/second.out").write_text("different baseline\n")
    missing = os.path.relpath(root / "absent.sh", home / "Scripts/utils")
    failed = regression_hook(root, home, "failed-analysis", finish="exit 143")
    interrupted = regression_hook(root, home, "interrupted-analysis", finish='kill -TERM "$$"')
    last = regression_hook(root, home, "finish-analysis")
    (unit / "tmconfig").write_text(option("POST_RUN_HOOKS", failed, missing, interrupted, last))
    saved, log = run_driver(root, home, REGRESSION, "collected", overrides=SCRATCH)
    warnings = (saved / "TMmsgs/result.1.Warnings").read_text()
    for message in ("exited with status 143", "cannot access or execute", "terminated by signal 15"):
        assert message in warnings and message in log, log
    hook_output = "failed-analysis\ninterrupted-analysis\nfinish-analysis\n"
    assert (saved / "TMmsgs/run.1.Post").read_text() == hook_output
    assert log.count(hook_output) == 1, log
    assert "PASS=1,  FAIL=1" in log and "OUTPUT DIFF" in log, log
    assert verdict(saved, REGRESSION, "first") == "SuccessExec"
    assert verdict(saved, REGRESSION, "second") == "DiffPgmOut"
    records = (saved / "TMmsgs/result.1").read_text().splitlines()
    assert sorted(records) == [
        f"{REGRESSION}/first.c SuccessExec", f"{REGRESSION}/second.c DiffPgmOut",
    ], records

    original = saved / REGRESSION
    reopened = root / "reopened"
    shutil.copytree(original, reopened, symlinks=True)
    original_output = (original / "second.out").read_bytes()
    result = subprocess.run(["./second.run.sh"], cwd=reopened, capture_output=True, timeout=15)
    assert result.returncode == 0, result
    assert (reopened / "second.out").read_bytes() == original_output == b"ran test\n"
    assert (original / "second.out").read_bytes() == original_output
    assert verdict(saved, REGRESSION, "second") == "DiffPgmOut"
    return {
        "exit_143_missing_hook_and_signal_15": "distinct warnings, later analysis still ran",
        "saved_case_verdicts": ["SuccessExec", "DiffPgmOut"],
        "replay": "runtime output reproduced in a copy, original output and verdict preserved",
    }


def application_setup(root, home):
    unit = root / "groups" / APPLICATION
    (unit / "Src").mkdir(parents=True)
    (root / "home").mkdir()
    (unit.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
    (unit / "Src/Makefile").write_text(
        ".PHONY: compile validate\ncompile:\n\t@test -f setup.ready\n\t@touch compiled\n"
        "validate:\n\t@test -f compiled\n\t@: > compare.results\n"
    )
    ready = write_hook(
        root, home, "prepare-app",
        f'[ "$#" -eq 2 ]\n[ "$1" = "{APPLICATION}" ]\n'
        '[ "$(pwd)" = "$2" ]\nprintf "setup input\\n" > "$2/setup.ready"\n',
    )
    failed = write_hook(root, home, "failed-app", 'printf "partial setup\\n" > "$2/setup.log"\nexit 142\n')
    last = write_hook(root, home, "finish-app", 'touch "$2/setup-finished"\n')
    (unit / "tmconfig").write_text(
        option("APPLICATION_SETUP_HOOKS", ready, failed, last)
    )
    saved, log = run_driver(
        root, home, APPLICATION, "setup-failed", overrides={**SCRATCH, "CLEAN": "true"},
    )
    assert (saved / "TMmsgs/result.1").read_text() == f"{APPLICATION} ScriptInternalError\n", log
    assert "APPLICATION_SETUP_HOOKS" in log and "exited with status 142" in log, log
    workspace = saved / APPLICATION
    assert (workspace / "setup.ready").read_text() == "setup input\n"
    assert (workspace / "setup.log").read_text() == "partial setup\n"
    for name in ("setup-finished", "compiled", "compare.results", f"{APPLICATION_NAME}.compile.sh"):
        assert not (workspace / name).exists(), name

    (unit / "tmconfig").write_text(option("APPLICATION_SETUP_HOOKS", ready, last))
    passed, log = run_driver(root, home, APPLICATION, "setup-passed", overrides=SCRATCH)
    assert verdict(passed, APPLICATION, APPLICATION_NAME) == "SuccessExec", log
    assert (passed / APPLICATION / "setup-finished").is_file()
    assert (passed / APPLICATION / "compare.results").read_bytes() == b""
    assert (workspace / "setup.log").read_text() == "partial setup\n"
    return {
        "exit_142": "ScriptInternalError, stopped remaining setup and test phases",
        "failure_artifacts": "partial setup kept with CLEAN=true",
        "success": "ordered setup, build and validation recorded SuccessExec",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-immediate-hooks-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "pre_run_hooks": pre_run(root / "pre", args.classic_home),
            "post_run_hooks": post_run(root / "post", args.classic_home),
            "application_setup_hooks": application_setup(root / "app", args.classic_home),
            "worker": "offline Classic TM with disposable scratch workspaces",
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
