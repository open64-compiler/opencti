"""Verify Classic source staging and final workspace permissions."""

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup
from immediate_hooks import write_hook


APPLICATION_NAME = "SourceApp[1]"
APPLICATION_UNIT = f"Applications/{APPLICATION_NAME}"
SCRIPT_UNIT = "ScriptSuites/DirectoryLinks"
SCRATCH = {"DTM_USE_REAL_WORKDIR": "false"}


def application(root, home):
    unit = root / "groups" / APPLICATION_UNIT
    source = unit / "Src"
    data = source / "input [arm64]"
    data.mkdir(parents=True)
    (root / "home").mkdir()
    (unit.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
    (data / "input.txt").write_text("application input\n")
    (source / "source alias").symlink_to(data.name, target_is_directory=True)
    (source / ".svn").mkdir()
    (source / ".svn/ignored").write_text("source control admin\n")
    (source / "Makefile").write_text(
        ".PHONY: compile validate\n"
        "compile:\n\t@grep -qx 'application input' 'source alias/input.txt'\n"
        "validate:\n\t@cat 'input [arm64]/input.txt' > compare.results\n"
    )

    saved, log = run_driver(root, home, APPLICATION_UNIT, "saved", overrides=SCRATCH)
    assert verdict(saved, APPLICATION_UNIT, APPLICATION_NAME) == "DiffPgmOut", log
    workspace = saved / APPLICATION_UNIT
    assert (workspace / "Makefile").readlink() == source / "Makefile"
    assert (workspace / "source alias").is_symlink()
    assert (workspace / data.name / "input.txt").readlink() == data / "input.txt"
    assert not (workspace / ".svn").exists()
    original = (workspace / "compare.results").read_bytes()
    assert original == b"application input\n"

    copy = root / "application-replay"
    shutil.copytree(workspace, copy, symlinks=True)
    result = subprocess.run([f"./{APPLICATION_NAME}.run.sh"], cwd=copy, capture_output=True, timeout=15)
    assert result.returncode == 1, result
    assert (copy / f"{APPLICATION_NAME}.result").read_text().strip() == "DiffPgmOut"
    assert (copy / "compare.results").read_bytes() == original
    assert (workspace / "compare.results").read_bytes() == original
    assert (data / "input.txt").read_bytes() == original
    return {"bracketed_unit": "staged source links and replayed the application mismatch in a copy"}


def directory_script(root, home):
    unit = root / "groups" / SCRIPT_UNIT
    source = unit / "Src"
    target = source / "fixture [arm64]"
    data = target / "nested (v1)"
    data.mkdir(parents=True)
    (root / "home").mkdir()
    (unit / "Masters").mkdir()
    (unit / "Masters/case.out").write_text("recorded baseline\n")
    (source / "case").symlink_to(target.name, target_is_directory=True)
    (target / ".missing").symlink_to("unavailable")
    (data / "input.txt").write_text("script fixture input\n")
    invoker = target / "invoke.sh"
    invoker.write_text(
        '#!/bin/sh\nset -eu\ntest "$1" = case\ntest -L .missing\ntest ! -e .missing\n'
        "cat 'nested (v1)/input.txt'\n"
    )
    invoker.chmod(0o755)
    collection = write_hook(root, home, "collect-directory", 'test -d "$1/case"\nprintf "case\\n"\n')
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        + option("SCRIPT_TEST_COLLECTION_HOOK", collection)
        + "SCRIPT_TEST_INVOKER=./invoke.sh\nMASTER_FILE_PATH=../Masters\n"
        "OUTPUT_COMPARE=true\nRUN_TESTS_CHECK_EXIT=true\n"
    )
    saved, log = run_driver(root, home, SCRIPT_UNIT, "saved", overrides=SCRATCH)
    assert verdict(saved, f"{SCRIPT_UNIT}/case", "case") == "DiffPgmOut", log
    workspace = saved / SCRIPT_UNIT / "case"
    assert (workspace / ".missing").is_symlink() and not (workspace / ".missing").exists()
    assert (workspace / data.name / "input.txt").readlink() == data / "input.txt"
    original = (workspace / "case.out").read_bytes()
    assert original == b"script fixture input\n"

    copy = root / "script-replay"
    shutil.copytree(workspace, copy, symlinks=True)
    result = subprocess.run(["./case.invoker.sh"], cwd=copy, capture_output=True, timeout=15)
    assert result.returncode == 0, result
    assert (copy / "case.out").read_bytes() == original
    assert (workspace / "case.out").read_bytes() == original
    assert (target / ".missing").readlink() == Path("unavailable")
    return {"directory_case": "followed the selected root alias and retained a dangling fixture link"}


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def permissions(root, home):
    unit = regression_setup(root, ["first"])
    hook = write_hook(root, home, "prepare-permissions", """\
neighbor="$(dirname "$TEST_WORK_DIR")/saved1"
mkdir -m 700 "$neighbor" "$2/group-dir" "$2/.first.run.123456"
printf 'original core\\n' > "$2/core"
printf 'private archived core\\n' > "$2/.first.run.123456/core"
printf 'neighbor core\\n' > "$neighbor/core"
chmod 600 "$2/core" "$2/.first.run.123456/core" "$neighbor/core"
ln -s "$neighbor/core" "$2/group-dir/core"
ln -s "$neighbor" "$2/linked-dir"
""")
    (unit / "tmconfig").write_text(option("PRE_RUN_HOOKS", hook))
    saved, log = run_driver(root, home, REGRESSION, "saved[1]")
    assert verdict(saved, REGRESSION, "first") == "SuccessExec", log
    workspace = saved / REGRESSION
    assert mode(workspace / "core") == 0o644
    assert mode(workspace / "group-dir") == 0o770
    assert mode(workspace / ".first.run.123456/core") == 0o600
    assert (workspace / "linked-dir").is_symlink()
    assert mode(root / "saved1/core") == 0o600
    assert mode(root / "saved1") == 0o700
    return {"permissions": "applied shared debugger access to the exact workspace and preserved sibling modes"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-source-paths-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "application": application(root / "application", args.classic_home),
            "script": directory_script(root / "script", args.classic_home),
            "meta_driver": permissions(root / "permissions", args.classic_home),
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
