"""Verify Classic script collection and saved invokers in offline Docker."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

from campaign_scripts import run
from collection_scripts import run_driver, verdict
from remote_recipes import executable


UNIT = "ScriptSuites/Audit"
MERGED_OUTPUT = b"stdout one\nstdout two\nstderr one\nstderr two\n"


def prepare(root, *, check_exit=True, failure=None, quoted_paths=False):
    unit = root / "groups" / UNIT
    source = unit / "Src/case"
    source.mkdir(parents=True)
    (unit / "Masters").mkdir()
    (unit / "Masters/case.out").write_bytes(MERGED_OUTPUT)
    (root / "home").mkdir()
    glue = source / ("invoke 'fixture' tool.sh" if quoted_paths else "invoke.sh")
    executable(glue, """\
test "$#" -eq 1 && test "$1" = case || exit 43
printf 'stdout one\\n'
printf 'stderr one\\n' >&2
printf 'stdout two\\n'
printf 'stderr two\\n' >&2
exit 7
""")
    collector = root / ("collector 'fixture' tool.sh" if quoted_paths else "collector.sh")
    body = f'''\
test "$#" -eq 1 && test -d "$1/case" || exit 42
printf '%s\\n' "$1" >> {shlex.quote(str(root / 'collector-calls'))}
printf 'case\\n'
'''
    if failure == "enumeration":
        body += 'if [ -n "$CTI_ENUMFILE" ]; then printf "partial collector output\\n" >&2; exit 7; fi\n'
    elif failure == "execution":
        body += 'if [ -z "$CTI_ENUMFILE" ]; then printf "partial collector output\\n" >&2; kill -TERM "$$"; fi\n'
    executable(collector, body)
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        f'SCRIPT_TEST_COLLECTION_HOOK="../../../..{collector}"\n'
        f'SCRIPT_TEST_INVOKER="./{glue.name}"\n'
        "MASTER_FILE_PATH=../Masters\n"
        "OUTPUT_COMPARE=true\n"
        f"RUN_TESTS_CHECK_EXIT={str(check_exit).lower()}\n"
    )
    return glue.name


def collector_failures(root, home):
    enum = root / "enumeration"
    prepare(enum, failure="enumeration")
    enum_work, enum_log = run_driver(enum, home, UNIT, "results", expected_status=17)
    messages = enum_work / "TMmsgs"
    assert (messages / "enumfile.1").read_bytes() == b""
    assert (messages / "result.1").read_text() == f"UNIT {UNIT} DriverInternalError\n"
    assert "status 7" in enum_log and "partial collector output" in enum_log, enum_log
    assert len((enum / "collector-calls").read_text().splitlines()) == 1
    assert not list(enum_work.rglob("*.invoker.sh"))

    execution = root / "execution"
    prepare(execution, failure="execution")
    Path("/tmp/dTM").mkdir(exist_ok=True)
    exec_work, exec_log = run_driver(
        execution, home, UNIT, "results", overrides={"DTM_USE_REAL_WORKDIR": "false"},
    )
    messages = exec_work / "TMmsgs"
    assert (messages / "enumfile.1").read_text() == f"{UNIT}/case\n"
    assert (messages / "result.1").read_text() == f"UNIT {UNIT} DriverInternalError\n"
    assert "signal 15" in exec_log and "partial collector output" in exec_log, exec_log
    assert "TOTAL TESTS=1,  PASS=0,  FAIL=1" in exec_log, exec_log
    assert len((execution / "collector-calls").read_text().splitlines()) == 2
    assert not list(exec_work.rglob("*.invoker.sh"))
    return {
        "enumeration": "exit 7 discarded partial output and recorded the driver error",
        "execution": "signal 15 stopped invocation and retained the saved enumeration",
    }


def saved_invokers(root, home):
    outcomes = {}
    for check_exit in (True, False):
        mode = "checked" if check_exit else "unchecked"
        fixture = root / mode
        glue = prepare(fixture, check_exit=check_exit, quoted_paths=True)
        results, log = run_driver(fixture, home, UNIT, "results")
        unit = f"{UNIT}/case"
        expected = "ScriptTestFailure" if check_exit else "SuccessExec"
        assert verdict(results, unit, "case") == expected, log
        original = results / unit
        assert (original / "case.out").read_bytes() == MERGED_OUTPUT
        collector_before = (fixture / "collector-calls").read_bytes()
        assert len(collector_before.splitlines()) == 2

        copied = fixture / "saved replay copy"
        shutil.copytree(original, copied, symlinks=True)
        previous = fixture / "previous output"
        previous.write_bytes(b"earlier evidence\n")
        output = copied / "case.out"
        output.unlink()
        output.hardlink_to(previous)
        part_one = copied / "case.out.1"
        part_one.symlink_to(previous)
        part_two = copied / "case.out.2"
        part_two.mkdir()
        replay = run(["./case.invoker.sh"], copied)
        assert replay.returncode == (7 if check_exit else 0), replay
        assert output.read_bytes() == MERGED_OUTPUT
        assert previous.read_bytes() == b"earlier evidence\n" and not output.samefile(previous)
        assert part_one.is_symlink() and part_two.is_dir()

        output.unlink()
        output.symlink_to(previous)
        linked = run(["./case.invoker.sh"], copied)
        assert linked.returncode == 1 and "Cannot publish script output" in linked.stderr, linked
        assert (copied / "case.result").read_text().strip() == "ScriptInternalError"
        assert output.is_symlink() and previous.read_bytes() == b"earlier evidence\n"

        output.unlink()
        output.write_bytes(MERGED_OUTPUT)
        (copied / glue).unlink()
        missing = run(["./case.invoker.sh"], copied)
        assert missing.returncode == 1 and "Cannot execute script invoker" in missing.stderr, missing
        assert (copied / "case.result").read_text().strip() == "ScriptInternalError"
        assert output.read_bytes() == MERGED_OUTPUT
        assert (fixture / "collector-calls").read_bytes() == collector_before
        assert (original / "case.out").read_bytes() == MERGED_OUTPUT
        outcomes[mode] = expected
    return {
        **outcomes,
        "literal_paths": "collector and invoker paths retained spaces and apostrophes",
        "captured_output": "stdout followed by stderr, with older hardlinked and symlinked evidence preserved",
        "missing_invoker": "ScriptInternalError even when program exit checking is disabled",
        "replay": "did not collect cases again",
    }


def literal_collector_argument(root, home):
    root.mkdir()
    collector = root / "literal collector.sh"
    executable(collector, 'printf "%s\\n" "$1"\n')
    source = root / "source directory's suite"
    result = subprocess.run(
        ["/usr/bin/perl", "-I", home / "Scripts/drivers/lib", "-MinvokeScript", "-e",
         r'invokeScriptToPipe(\*PIPE, @ARGV) or exit 1; print while <PIPE>; close(PIPE) or exit 2;',
         collector, source],
        cwd=root, env={**os.environ, "CTI_SHELL": "/bin/sh"}, capture_output=True, text=True, timeout=15,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, str(source) + "\n", ""), result
    return "collector received the source path as one argument"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-script-invocation-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "collector_failures": collector_failures(root / "collector", args.classic_home),
            "collector_argument": literal_collector_argument(root / "argument", args.classic_home),
            "saved_invokers": saved_invokers(root / "invoker", args.classic_home),
        }
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
