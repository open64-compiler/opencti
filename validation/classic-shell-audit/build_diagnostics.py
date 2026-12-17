"""Verify Classic compile and link diagnostics through the regression driver."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import FIXTURES, run_driver, verdict


UNIT = "Regression/BuildDiagnostics"
PASSING_SOURCE = '#include <stdio.h>\nint main(void) { puts("ready"); return 0; }\n'
REJECTED_SOURCE = "#error deliberate compiler rejection\n"
UNLINKABLE_SOURCE = "extern int absent(void);\nint main(void) { return absent(); }\n"


def prepare(root, home):
    unit = root / "groups" / UNIT
    source = unit / "Src"
    source.mkdir(parents=True)
    masters = unit / "Masters"
    masters.mkdir()
    (root / "home").mkdir()
    config = (FIXTURES / "groups/Regression/tmconfig").read_text()
    (unit.parent / "tmconfig").write_text(config.replace("FT01 FT02 FT03 FT03NoMaster", "BuildDiagnostics"))

    cases = {
        "passing": (PASSING_SOURCE, "", "SuccessExec"),
        "compile_failure": (REJECTED_SOURCE, "", "CompileErr"),
        "compile_negative": (REJECTED_SOURCE, "CT_NEG=true", "SuccessExec"),
        "compile_bad_pass": (PASSING_SOURCE, "CT_NEG=true", "CompileBadPass"),
        "link_failure": (UNLINKABLE_SOURCE, "", "LinkErr"),
        "link_negative": (UNLINKABLE_SOURCE, "LT_NEG=true\nRUN_TESTS=false\nLINK_TESTS_EXE=true", "SuccessExec"),
        "link_bad_pass": (PASSING_SOURCE, "LT_NEG=true\nRUN_TESTS=false\nLINK_TESTS_EXE=true", "LinkBadPass"),
        "unchecked_compile": (REJECTED_SOURCE, "CT_CHECK_EXIT=false\nLINK_TESTS=false\nRUN_TESTS=false", "SuccessExec"),
        "accumulate": (PASSING_SOURCE, "MULTIPLE_ITERATIONS=2\nMULTIPLE_ITERATIONS_ERR_ACCUM=true", "SuccessExec"),
        "reset": (PASSING_SOURCE, "MULTIPLE_ITERATIONS=2", "SuccessExec"),
    }
    for name, (text, options, _) in cases.items():
        (source / f"{name}.c").write_text(text)
        (source / f"{name}.tmconfig").write_text(options + "\n")
        (masters / f"{name}.out").write_text("ready\n")

    (source / "pair.list").write_text("first.c second.c\n")
    (source / "first.c").write_text("#warning first translation unit\n" + PASSING_SOURCE)
    (source / "second.c").write_text("#warning second translation unit\nint second(void) { return 0; }\n")
    (masters / "pair.out").write_text("ready\n")

    trace = root / "compiler.log"
    compiler = root / "recording-gcc"
    compiler.write_text(f'''#!/usr/bin/python3
import os
from pathlib import Path
import sys
phase = "compile" if "-c" in sys.argv[1:] else "link"
with open({str(trace)!r}, "a") as log:
    print(phase, file=log)
print(phase + " stdout", flush=True)
print(phase + " stderr", file=sys.stderr, flush=True)
if phase == "link" and Path("block-link-publication").exists():
    Path("link_negative.err").unlink()
    Path("link_negative.err").mkdir()
os.execv("/usr/bin/gcc", ["gcc", *sys.argv[1:]])
''')
    compiler.chmod(0o755)
    saved, log = run_driver(root, home, UNIT, "saved", overrides={
        "CC": str(compiler), "DTM_USE_REAL_WORKDIR": "false",
    })
    expected_verdicts = {name: values[2] for name, values in cases.items()}
    expected_verdicts["pair"] = "SuccessExec"
    verdicts = {name: verdict(saved, UNIT, name) for name in expected_verdicts}
    assert verdicts == expected_verdicts, log
    work = saved / UNIT
    for name in ("compile_failure", "compile_negative", "unchecked_compile"):
        assert "deliberate compiler rejection" in (work / f"{name}.err").read_text()
    for name in ("link_failure", "link_negative"):
        assert "undefined reference" in (work / f"{name}.err").read_text()
    expected = "compile stdout\ncompile stderr\nlink stdout\nlink stderr\n"
    assert (work / "accumulate.err").read_text() == expected * 2
    assert (work / "reset.err").read_text() == expected
    pair = (work / "pair.err").read_text()
    assert pair.count("compile stdout\n") == 2
    assert pair.index("first translation unit") < pair.index("second translation unit") < pair.index("link stdout")
    return work, trace, verdicts


def run_phase(unit, recipe):
    return subprocess.run(
        [unit / recipe], cwd=unit, capture_output=True, text=True, timeout=30,
    )


def replay(root, saved, trace):
    attempt = root / "reopened attempt"
    shutil.copytree(saved, attempt, symlinks=True)

    retained = root / "original logs"
    retained.mkdir()
    original_stdout = retained / "compiler stdout"
    original_stderr = retained / "compiler stderr"
    original_stdout.write_text("prior compiler stdout\n")
    original_stderr.write_text("prior compiler stderr\n")
    stdout_link = attempt / "passing.err.1"
    stderr_link = attempt / "passing.err.2"
    stdout_link.symlink_to(original_stdout)
    os.link(original_stderr, stderr_link)
    diagnostic = attempt / "passing.err"
    diagnostic.unlink()
    diagnostic.symlink_to(saved / "passing.err")
    original_diagnostic = (saved / "passing.err").read_bytes()

    result = run_phase(attempt, "passing.compile.sh")
    assert result.returncode == 0, result
    assert original_stdout.read_text() == "prior compiler stdout\n", "compile replay modified linked stdout"
    assert original_stderr.read_text() == "prior compiler stderr\n", "compile replay modified linked stderr"
    assert (saved / "passing.err").read_bytes() == original_diagnostic
    assert stdout_link.is_symlink() and stderr_link.samefile(original_stderr)
    assert not diagnostic.is_symlink()
    compile_log = "compile stdout\ncompile stderr\n"
    assert diagnostic.read_text() == compile_log

    prior_compile = retained / "compiler diagnostics"
    diagnostic.rename(prior_compile)
    os.link(prior_compile, diagnostic)
    result = run_phase(attempt, "passing.link.sh")
    assert result.returncode == 0, result
    assert diagnostic.read_text() == compile_log + "link stdout\nlink stderr\n"
    assert prior_compile.read_text() == compile_log, "link replay modified the original compile log"
    assert original_stdout.read_text() == "prior compiler stdout\n"
    assert original_stderr.read_text() == "prior compiler stderr\n"
    assert not list(attempt.glob(".cti-build-log.*"))

    blocking_path = attempt / "compile_negative.err"
    blocking_path.unlink()
    blocking_path.mkdir()
    sentinel = blocking_path / "previous"
    sentinel.write_text("keep me\n")
    compiler_invocations = trace.read_bytes()
    result = run_phase(attempt, "compile_negative.compile.sh")
    assert result.returncode == 1, result
    assert "Cannot prepare diagnostic log" in result.stderr, result
    assert (attempt / "compile_negative.result").read_text().strip() == "DriverInternalError"
    assert trace.read_bytes() == compiler_invocations, "compiler ran despite a blocked diagnostic path"
    assert sentinel.read_text() == "keep me\n"


def blocked_publication(root, saved):
    attempt = root / "blocked publication"
    shutil.copytree(saved, attempt, symlinks=True)
    (attempt / "block-link-publication").touch()
    diagnostic = saved / "link_negative.err"
    original = diagnostic.read_bytes()

    result = run_phase(attempt, "link_negative.link.sh")
    assert result.returncode == 1, result
    assert "Cannot publish diagnostic log" in result.stderr, result
    assert (attempt / "link_negative.result").read_text().strip() == "DriverInternalError"
    assert not list((attempt / "link_negative.err").iterdir())
    capture, = attempt.glob(".cti-build-log.*")
    assert (capture / "stdout").read_text() == "link stdout\n"
    assert "undefined reference" in (capture / "stderr").read_text()
    assert "undefined reference" in (capture / "link_negative.err").read_text()
    assert diagnostic.read_bytes() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-classic-build-diagnostics-", dir="/tmp") as directory:
        root = Path(directory)
        saved, trace, verdicts = prepare(root, args.classic_home)
        replay(root, saved, trace)
        blocked_publication(root, saved)
    print(json.dumps({
        "platform": f"{os.uname().sysname}/{os.uname().machine}",
        "verdicts": verdicts,
        "multiple_sources": "preserved diagnostic order from both translation units through link",
        "iterations": "verified default diagnostic reset and explicit accumulation",
        "replay": "preserved linked evidence and recorded stdout before stderr",
        "blocked_log": "recorded DriverInternalError before invoking the compiler in a negative case",
        "blocked_publication": "retained linker streams and recorded DriverInternalError for a blocked negative link log",
    }, indent=2))


if __name__ == "__main__":
    main()
