"""Verify Classic regression, script, and application workspace finalization."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup
from immediate_hooks import write_hook


SCRIPT_UNIT = "ScriptSuites/FlatCase"
APPLICATION_UNIT = "Applications/AuditApp"
CLEAN_SCRATCH = {"CLEAN": "true", "DTM_USE_REAL_WORKDIR": "false"}


def regression(root, home):
    unit = regression_setup(root, ["first", "second"])
    (unit / "Masters/first.out").write_text("different baseline\n")
    pre = write_hook(root, home, "prepare-workspace", """\
mkdir "$2/.first" "$2/blocked"
printf 'older workspace\n' > "$2/.first/old"
printf 'older evidence\n' > "$2/blocked/old"
printf 'older report\n' > "$2/repeated.out"
ln -s ../unavailable "$2/repeated-link"
printf 'older different target\n' > "$2/old-payload"
ln -s old-payload "$2/different-target"
printf 'older same target name\n' > "$2/repeated-payload"
ln -s repeated-payload "$2/same-target"
printf 'shared input\n' > "$2/shared-input"
ln -s shared-input "$2/shared-link"
""")
    setup = write_hook(root, home, "generate-evidence", """\
[ "$2" = first.c ] || exit 0
printf 'short diagnostic\n' > .x
printf 'linked data\n' > 'data [arm 64]'
ln -s 'data [arm 64]' 'data link'
printf 'new evidence\n' > blocked
printf 'new report\n' > repeated.out
ln -s ../unavailable repeated-link
printf 'new different target\n' > new-payload
ln -s new-payload different-target
printf 'new same target name\n' > repeated-payload
ln -s repeated-payload same-target
ln -s repeated-payload new-name
mkdir nested
ln -s ../repeated-payload nested/inside
ln -s .. nested/workspace-root
ln -s ../shared-input shared-link
""")
    (unit / "tmconfig").write_text(option("PRE_RUN_HOOKS", pre) + option("RUN_TESTS_HOOKS", setup))
    saved, log = run_driver(root, home, REGRESSION, "saved", overrides=CLEAN_SCRATCH)
    directory = saved / REGRESSION
    assert "PASS=1,  FAIL=1" in log, log
    assert verdict(saved, REGRESSION, "first") == "DiffPgmOut"
    assert not list(directory.glob("second*")), list(directory.iterdir())
    assert (directory / ".x").read_text() == "short diagnostic\n"
    assert (directory / ".first/old").read_text() == "older workspace\n"
    assert (directory / "blocked/old").read_text() == "older evidence\n"
    new_evidence, = directory.glob(".cti-relocate.*/workspace/blocked")
    assert new_evidence.read_text() == "new evidence\n"
    assert (directory / "repeated.out").read_text() == "older report\n"
    assert (new_evidence.parent / "repeated.out").read_text() == "new report\n"
    assert (directory / "repeated-link").readlink() == Path("../unavailable")
    staged = new_evidence.parent.relative_to(directory)
    assert "cannot relocate blocked" in log and str(new_evidence.relative_to(directory)) in log, log
    link = directory / "data link"
    assert link.readlink() == Path("data [arm 64]") and link.read_text() == "linked data\n"

    def assert_links(workspace):
        expected_links = {
            Path("different-target"): "older different target\n",
            staged / "different-target": "new different target\n",
            Path("same-target"): "older same target name\n",
            staged / "same-target": "new same target name\n",
            Path("new-name"): "new same target name\n",
            Path("nested/inside"): "new same target name\n",
            Path("shared-link"): "shared input\n",
        }
        for name, contents in expected_links.items():
            link = workspace / name
            assert link.is_symlink() and not link.readlink().is_absolute(), name
            assert link.resolve().is_relative_to(workspace.resolve()), name
            assert link.read_text() == contents, name
        assert (workspace / "nested/workspace-root").resolve() == workspace.resolve()

    assert_links(directory)
    assert (directory / staged / "repeated-link").is_symlink()
    assert not (directory / staged / "shared-link").is_symlink()
    copied = root / "replay copy"
    shutil.copytree(directory, copied, symlinks=True)
    original_output = (directory / "first.out").read_bytes()
    run = subprocess.run(["./first.run.sh"], cwd=copied, capture_output=True, timeout=15)
    assert run.returncode == 0, run
    assert (copied / "first.out").read_bytes() == original_output == b"ran test\n"
    assert_links(copied)
    assert_links(directory)
    assert (directory / "first.out").read_bytes() == original_output
    assert verdict(saved, REGRESSION, "first") == "DiffPgmOut"
    return {
        "mismatch": "flat layout retained .x, a literal filename, and a relative symlink",
        "collision": "older files survived and conflicting new artifacts were saved in staging",
        "relative_links": "same-name links resolved to both original payloads after collection and copied replay",
        "pass": "CLEAN=true removed only the passing case",
        "replay": "regenerated output in a copy with the original result preserved",
    }


def scripted(root, home):
    unit = root / "groups" / SCRIPT_UNIT
    source = unit / "Src"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    (unit / "Masters").mkdir()
    (unit / "Masters/case.out").write_text("expected output\n")
    (source / "case.txt").write_text("script output\n")
    invoker = source / "invoke.sh"
    invoker.write_text("""#!/bin/sh
set -eu
test "$#" -eq 1 && test "$1" = case.txt
printf 'script diagnostic\n' > .d
printf 'generated input\n' > 'new [input].txt'
ln -s 'new [input].txt' 'new link'
cat "$1"
""")
    invoker.chmod(0o755)
    collection = write_hook(root, home, "collect-flat-case", """\
test -f "$1/case.txt"
printf 'case.txt\n'
""")
    (unit / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        + option("SCRIPT_TEST_COLLECTION_HOOK", collection)
        + "SCRIPT_TEST_INVOKER=./invoke.sh\nTEST_AUXFILES=invoke.sh\n"
        "MASTER_FILE_PATH=../Masters\nOUTPUT_COMPARE=true\nRUN_TESTS_CHECK_EXIT=true\n"
    )
    saved, log = run_driver(root, home, SCRIPT_UNIT, "saved", overrides=CLEAN_SCRATCH)
    directory = saved / SCRIPT_UNIT
    assert verdict(saved, SCRIPT_UNIT, "case") == "DiffPgmOut", log
    assert (directory / ".d").read_text() == "script diagnostic\n"
    assert (directory / "new link").readlink() == Path("new [input].txt")
    assert (directory / "new link").read_text() == "generated input\n"
    assert not list(directory.glob(".cti-relocate.*"))
    assert (directory / "case.out").read_text() == "script output\n"
    return {"mismatch": "flat script workspace kept .d, a literal filename, and a relative symlink"}


def application(root, home):
    unit = root / "groups" / APPLICATION_UNIT
    source = unit / "Src"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    (source / "Makefile").write_text(
        ".PHONY: compile validate\ncompile:\n\t@:\nvalidate:\n\t@: > compare.results\n"
    )
    setup = write_hook(root, home, "seed-sibling", """\
sibling=$(dirname "$TEST_WORK_DIR")/saved1/$1
mkdir -p "$sibling"
printf 'other workspace\n' > "$sibling/original.txt"
""")
    (unit / "tmconfig").write_text(
        "UNIT_DRIVER=application.pl\n" + option("APPLICATION_SETUP_HOOKS", setup)
    )
    # Inspect the real work directory so the test can see both siblings
    # after the application driver's cleanup step.
    saved, log = run_driver(root, home, APPLICATION_UNIT, "saved[1]", overrides={"CLEAN": "true"})
    assert "PASS=1,  FAIL=0" in log, log
    assert (saved / "TMmsgs/result.1").read_text() == f"{APPLICATION_UNIT} SuccessExec\n"
    assert not (saved / APPLICATION_UNIT).exists(), list((saved / "Applications").iterdir())
    assert (root / "saved1" / APPLICATION_UNIT / "original.txt").read_text() == "other workspace\n"
    return {"pass": "CLEAN=true removed only the application in saved[1] and preserved the one in saved1"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-finalize-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "regression": regression(root / "regression", args.classic_home),
            "script": scripted(root / "script", args.classic_home),
            "application": application(root / "application", args.classic_home),
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
