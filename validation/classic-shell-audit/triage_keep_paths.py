"""Verify Classic triage configuration, KEEP cleanup and directory-case relocation."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup
from immediate_hooks import write_hook


APP = "Applications/KeepApp"
SCRIPT = "ScriptSuites/KeepDirectory"
SCRATCH = {"DTM_USE_REAL_WORKDIR": "false"}
KEEP_PROBE = r'''
printf '%s\n' "${HP_BE_DEBUG-}" > keep-options
case "${HP_BE_DEBUG-}" in
    KEEP=*) keep=$HP_BE_DEBUG; keep=${keep#KEEP=}; keep=${keep%%:*} ;;
    *) return 0 2>/dev/null || exit 0 ;;
esac
mkdir -p "$keep/nested"
printf '<build><file>%s/%s</file></build>\n' "$PWD" "$KEEP_INPUT" > "$keep/buildlog.xml"
'''


def executable(path, body):
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o755)
    return path


def analyzer(root):
    probe = root / "read keep.pl"
    probe.write_text(
        'use strict;\nmy %opts = @ARGV;\n'
        'open(my $log, "<", "$opts{\'--keep-directory\'}/buildlog.xml") or die $!;\n'
        'print <$log>;\n'
    )
    return probe


def application_setup(root, *, passing=False, options=""):
    unit = root / "groups" / APP
    source = unit / "Src"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    (unit.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
    (unit / "tmconfig").write_text(options)
    (source / "input.txt").write_text("application evidence\n")
    executable(source / "keep-probe", 'KEEP_INPUT=input.txt\n' + KEEP_PROBE)
    marker = "@: > compare.results" if passing else "@echo application-mismatch > compare.results"
    (source / "Makefile").write_text(f".PHONY: compile validate\ncompile:\n\t@./keep-probe\nvalidate:\n\t{marker}\n")
    return unit


def reopen(workspace, copy, case, expected):
    shutil.copytree(workspace, copy, symlinks=True)
    result = subprocess.run([f"./{case}.triage.sh"], cwd=copy, capture_output=True, timeout=15)
    assert result.returncode == 0, (result, (copy / f"{case}.triage.out").read_text())
    assert ElementTree.parse(copy / f"{case}.triage.out").findtext("file") == str(expected)


def application_options(root, home):
    application_setup(root, options="TRIAGE=true\n")
    saved, log = run_driver(
        root, home, APP, "saved", overrides={**SCRATCH, "TRIAGE_SCRIPT": str(analyzer(root))},
    )
    workspace = saved / APP
    assert verdict(saved, APP, "KeepApp") == "DiffPgmOut", log
    assert (workspace / "KeepApp.keep/buildlog.xml").is_file(), log
    reopen(workspace, root / "copied application", "KeepApp", workspace / "input.txt")
    return "unit-configured TRIAGE captured KEEP and replayed the application mismatch from a copy"


def regression_options(root, home):
    unit = regression_setup(root, ["first", "second"])
    (unit / "Masters/first.out").write_text("different baseline\n")
    (unit / "Src/first.tmconfig").write_text("TRIAGE=true\n")
    compiler = executable(root / "compiler", 'KEEP_INPUT=first.c\n' + KEEP_PROBE.replace(
        '    *) return 0 2>/dev/null || exit 0 ;;', '    *) exec /usr/bin/gcc "$@" ;;',
    ) + '\nexec /usr/bin/gcc "$@"\n')
    saved, log = run_driver(
        root, home, REGRESSION, "saved",
        overrides={**SCRATCH, "CC": str(compiler), "TRIAGE_SCRIPT": str(analyzer(root))},
    )
    workspace = saved / REGRESSION
    assert verdict(saved, REGRESSION, "first") == "DiffPgmOut", log
    assert verdict(saved, REGRESSION, "second") == "SuccessExec", log
    assert (workspace / "first.keep/buildlog.xml").is_file(), log
    assert not (workspace / "second.keep").exists() and not (workspace / "second.triage.sh").exists()
    reopen(workspace, root / "copied regression", "first", workspace / "first.c")
    return "test-configured TRIAGE captured only the selected case and replayed from a copy"


def explicit_keep(root, home):
    application_setup(root)
    name = """external  [CPU] "compiler's output" $KEEP_LITERAL ${BRACED_LITERAL}"""
    keep = root / name
    escaped = name.replace("$", "\\$")
    saved, log = run_driver(
        root, home, APP, "saved",
        overrides={**SCRATCH, "TRIAGE_SCRIPT": str(analyzer(root)), "KEEP_ROOT": str(root),
                   "KEEP_LITERAL": "should not expand", "BRACED_LITERAL": "should not expand",
                   "HP_BE_DEBUG": f"KEEP=$KEEP_ROOT/{escaped}:NOCOPY"},
    )
    workspace = saved / APP
    assert verdict(saved, APP, "KeepApp") == "DiffPgmOut", log
    assert (workspace / "keep-options").read_text() == f"KEEP={keep}:NOCOPY\n"
    saved_value = subprocess.check_output(
        ["/bin/sh", "-ec", '. ./KeepApp.env; printf "%s\\n" "$HP_BE_DEBUG"'],
        cwd=workspace, env={**os.environ, "KEEP_ROOT": "/unrelated"},
    )
    assert saved_value == f"KEEP={keep}:NOCOPY\n".encode()
    assert ElementTree.parse(keep / "buildlog.xml").findtext("file") == str(workspace / "input.txt")
    reopen(workspace, root / "explicit keep replay", "KeepApp", workspace / "input.txt")
    return "preserved quotes, spaces, and escaped dollars while resolving the unescaped directory variable"


def passing_cleanup(root, home):
    application_setup(root, passing=True)
    neighbor = root / "saved1" / APP / "KeepApp.keep"
    neighbor.mkdir(parents=True)
    existing = neighbor / "previous"
    existing.write_text("neighboring evidence\n")
    saved, log = run_driver(
        root, home, APP, "saved[1]", overrides={"TRIAGE": "true", "TRIAGE_SCRIPT": str(analyzer(root))},
    )
    assert verdict(saved, APP, "KeepApp") == "SuccessExec", log
    assert not (saved / APP / "KeepApp.keep").exists()
    assert list(neighbor.iterdir()) == [existing]
    assert existing.read_text() == "neighboring evidence\n"
    return "removed only the passing application's exact automatic KEEP directory"


def failure_cleanup(root, home):
    unit = regression_setup(root, ["first"])
    (unit / "Masters/first.out").write_text("different baseline\n")
    existing = root / "outside evidence"
    existing.mkdir()
    sentinel = existing / "preserved.o"
    sentinel.write_text("shared evidence\n")
    compiler = executable(root / "compiler", 'KEEP_INPUT=first.c\n' + KEEP_PROBE + f'''
printf 'generated\\n' > "$keep/nested/generated.o"
printf 'generated\\n' > "$keep/generated.o"
printf 'IPA\\n' > "$keep/_ipa.input"
printf 'build\\n' > "$keep/buildme"
printf 'make\\n' > "$keep/Makefile"
printf 'hidden\\n' > "$keep/.private"
[ -L "$keep/shared" ] || ln -s {shlex.quote(str(existing))} "$keep/shared"
printf 'linked payload\\n' > "$keep/linked-payload.o"
[ -L "$keep/internal" ] || ln -s linked-payload.o "$keep/internal"
printf 'hidden link payload\\n' > "$keep/hidden-payload.o"
[ -L "$keep/.retained" ] || ln -s hidden-payload.o "$keep/.retained"
mkdir -p "$keep/.private-dir"
printf 'nested hidden link payload\\n' > "$keep/nested-hidden-payload.o"
[ -L "$keep/.private-dir/retained" ] || ln -s ../nested-hidden-payload.o "$keep/.private-dir/retained"
exec /usr/bin/gcc "$@"
''')
    saved, log = run_driver(
        root, home, REGRESSION, "saved",
        overrides={**SCRATCH, "TRIAGE": "true", "CC": str(compiler), "TRIAGE_SCRIPT": str(analyzer(root))},
    )
    assert verdict(saved, REGRESSION, "first") == "DiffPgmOut", log
    keep = saved / REGRESSION / "first.keep"
    for item in ("buildlog.xml", "_ipa.input", "buildme", "Makefile", ".private"):
        assert (keep / item).is_file(), item
    assert not (keep / "generated.o").exists() and not (keep / "nested/generated.o").exists()
    assert (keep / "shared").readlink() == existing
    assert (keep / "internal").is_symlink()
    assert (keep / "internal").read_text() == "linked payload\n"
    assert sentinel.read_text() == "shared evidence\n"
    copy = root / "copied keep failure"
    shutil.copytree(keep, copy, symlinks=True)
    for tree in (keep, copy):
        for path, expected in {
            ".retained": "hidden link payload\n",
            ".private-dir/retained": "nested hidden link payload\n",
        }.items():
            link = tree / path
            assert link.is_symlink() and link.read_text() == expected, link
    return "pruned regenerable files while preserving build inputs and visible and hidden symlink payloads"


def directory_script(root, home):
    unit = root / "groups" / SCRIPT
    source = unit / "Src/case.dir"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    (unit / "Masters").mkdir()
    (unit / "Masters/case.out").write_text("different baseline\n")
    (source / "input.txt").write_text("script evidence\n")
    executable(source / "invoke.sh", 'KEEP_INPUT=input.txt\n' + KEEP_PROBE + '\ncat input.txt\n')
    collect = write_hook(root, home, "list-directory", 'printf "case.dir\\n"\n')
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n" + option("SCRIPT_TEST_COLLECTION_HOOK", collect)
        + "SCRIPT_TEST_INVOKER=./invoke.sh\nMASTER_FILE_PATH=../Masters\nOUTPUT_COMPARE=true\n"
    )
    saved, log = run_driver(root, home, SCRIPT, "saved", overrides={**SCRATCH, "HP_BE_DEBUG": "KEEP=keep:NOCOPY"})
    workspace = saved / SCRIPT / "case.dir"
    assert verdict(saved, f"{SCRIPT}/case.dir", "case") == "DiffPgmOut", log
    buildlog = workspace / "keep/buildlog.xml"
    assert ElementTree.parse(buildlog).findtext("file") == str(workspace / "input.txt")
    original = buildlog.read_bytes()
    copy = root / "copied script directory"
    shutil.copytree(workspace, copy, symlinks=True)
    result = subprocess.run(["./case.invoker.sh"], cwd=copy, capture_output=True, timeout=15)
    assert result.returncode == 0, result
    assert (copy / "case.out").read_text() == "script evidence\n"
    assert buildlog.read_bytes() == original
    return "recorded the renamed saved directory and replayed its invoker from a copy"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    home = parser.parse_args().classic_home
    Path("/tmp/dTM").mkdir(exist_ok=True)
    checks = (application_options, regression_options, explicit_keep, passing_cleanup, failure_cleanup, directory_script)
    with TemporaryDirectory(prefix="opencti-triage-keep-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            **{check.__name__: check(root / check.__name__, home) for check in checks},
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
