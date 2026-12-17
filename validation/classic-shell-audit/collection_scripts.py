"""Verify Classic campaign logs and verdicts in a disposable configured worker."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "validation/phase0/legacy/fixtures"


def run_driver(root, home, selection, name, collection=None, *, overrides=None, expected_status=0):
    options = root / f"{name}.opt"
    lines = [
        (FIXTURES / "phase0.opt").read_text(),
        f"export CTI_GROUPS={root / 'groups'}",
        f'export SELECTIONS="{selection}"',
        "export DTM_USE_REAL_WORKDIR=true",
        "export CTI_TIME_COMMAND=/usr/bin/env",
        'export COMPILER_VERSION="fixture-v1 GCC"',
    ]
    if collection is not None:
        # Environment setup and recipe execution use independent shell scripts.
        lines += ["export CTI_COLLECT_DATA=true", f'export CTI_COLLECT_DATA_LOGDIR="{collection}"']
    else:
        lines.append("export CTI_COLLECT_DATA=false")
    if overrides:
        lines.extend(f"export {key}={shlex.quote(value)}" for key, value in overrides.items())
    options.write_text("\n".join(lines) + "\n")
    work = root / name
    tm_log = root / f"{name}.tm.log"
    env = {**os.environ, "CTI_HOME": str(home), "HOME": str(root / "home")}
    result = subprocess.run(
        ["/usr/bin/perl", home / "bin/TM.pl", "-nod", "-nomail", "-f", options,
         "-w", work, "-l", tm_log, "run"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == expected_status, result
    summary = tm_log.read_text() if expected_status == 0 or tm_log.is_file() else ""
    return work, summary + result.stdout + result.stderr


def verdict(work, unit, case):
    result = work / unit / f"{case}.result"
    assert result.is_file(), (result, sorted(path.name for path in result.parent.iterdir()))
    return result.read_text().strip()


def log_for(directory, case):
    logs = list(directory.glob(f"{case}.*.log"))
    assert len(logs) == 1, (case, logs)
    return logs[0].read_text()


def check(home, root):
    groups = root / "groups"
    shutil.copytree(FIXTURES / "groups", groups)
    shutil.copytree(ROOT / "cti_groups/Perf", groups / "Perf", symlinks=True)
    script_group = groups / "ScriptSuites"
    adoption = ROOT / "validation/phase0/adoption-fixtures/script"
    script_sources = script_group / "Collection/Src"
    shutil.copytree(adoption / "Src", script_sources)
    shutil.copy2(adoption / "invoke.sh", script_sources)
    masters = script_sources.parent / "Masters"
    masters.mkdir()
    shutil.copy2(script_sources / "case.txt", masters / "case.out")
    (script_group / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        "SCRIPT_TEST_COLLECTION_HOOK=../../../../src/validation/phase0/adoption-fixtures/script/collect.sh\n"
        "SCRIPT_TEST_INVOKER=./invoke.sh\n"
        "TEST_AUXFILES=invoke.sh\n"
        "MASTER_FILE_PATH=../Masters\n"
        "OUTPUT_COMPARE=true\n"
        "RUN_TESTS_CHECK_EXIT=true\n"
    )
    (root / "home").mkdir()
    collection = root / "collection [CPU] logs"
    report_dir = collection / "with-collection.opt.collect"
    report_dir.mkdir(parents=True)
    earlier = report_dir / "retained.earlier.log"
    earlier.write_text("previous attempt\n")

    selection = "Regression/FT01 Regression/FT02 Regression/FT03 Perf/ex1 ScriptSuites/Collection"
    reference, ref_log = run_driver(root, home, selection, "without-collection")
    observed, tm_log = run_driver(root, home, selection, "with-collection", collection)
    cases = {
        "compile_error": ("Regression/FT01", "CompileErr"),
        "runtime_error": ("Regression/FT02", "ExecErr"),
        "output_mismatch": ("Regression/FT03", "DiffPgmOut"),
        "ex1": ("Perf/ex1", "SuccessExec"),
        "case": ("ScriptSuites/Collection", "ScriptTestFailure"),
    }
    assert "TOTAL TESTS=5" in ref_log and "TOTAL TESTS=5" in tm_log, (ref_log[-8000:], tm_log[-8000:])
    for case, (unit, expected) in cases.items():
        assert verdict(reference, unit, case) == verdict(observed, unit, case) == expected, tm_log
    assert earlier.read_text() == "previous attempt\n"
    collected = sorted(path.name for path in report_dir.iterdir())
    assert len(collected) == len(cases) + 1, (collected, tm_log[-6000:])
    assert not list(observed.rglob("dirname"))

    compile_log = log_for(report_dir, "compile_error")
    assert "#--- Compile CMD" in compile_log and "compile_error.c" in compile_log
    assert "error:" in compile_log and "Compile finished: 1" in compile_log
    assert "Link started" not in compile_log and "Run started" not in compile_log

    runtime_log = log_for(report_dir, "runtime_error")
    assert "#--- Link CMD" in runtime_log and "Link finished: 0" in runtime_log
    assert "#--- Run CMD" in runtime_log and "Run finished: 7" in runtime_log, runtime_log
    assert "runtime failure" in runtime_log

    mismatch_log = log_for(report_dir, "output_mismatch")
    assert "Run finished: 0" in mismatch_log and "Execution output compare finished: 1" in mismatch_log, mismatch_log

    # Match the original saved Make invocation, including the variable reference.
    app_log = log_for(report_dir, "ex1")
    assert "VENDOR=GCC\n" in app_log and "REVISION=fixture-v1\n" in app_log
    assert "#--- Compile CMD\n" in app_log and "gmake" in app_log
    recipe = (observed / "Perf/ex1/ex1.run.sh").read_text()
    make_line, = [line for line in recipe.splitlines() if "gmake" in line and " validate " in line]
    assert make_line in app_log, (make_line, app_log[-4000:])
    assert "Compile finished: 0" in app_log and "Run finished: 0" in app_log
    assert (observed / "Perf/ex1/compare.results").read_bytes() == b""

    script_log = log_for(report_dir, "case")
    assert "Recipe: ./case.invoker.sh" in script_log
    assert "original-script-input" in script_log and "Invoker finished: 7" in script_log

    original_logs = {path: path.read_bytes() for path in report_dir.iterdir()}
    unit = observed / "Regression/FT03"
    # Both subshells expand $$ to the parent shell's PID. Each sources the
    # saved recipe and exits independently with its original verdict.
    replay_twice = """
snapshot=$2
prefix="$1/output_mismatch.$(date +%Y_%m_%d).$$"
replay() {
    status=0
    (. ./output_mismatch.sh) || status=$?
    test "$status" -eq 1
    test "$(cat output_mismatch.result)" = DiffPgmOut
}
replay
first_log="$prefix.log"
cp "$first_log" "$snapshot"
replay
cmp "$first_log" "$snapshot"
printf '%s\\n' "$prefix"
"""
    replay = subprocess.run(
        ["/bin/sh", "-ec", replay_twice, "replay", report_dir, root / "first-replay.log"],
        cwd=unit, capture_output=True, text=True, timeout=30,
    )
    assert replay.returncode == 0, replay
    prefix = Path(replay.stdout.splitlines()[-1]).name
    replay_logs = [report_dir / f"{prefix}{suffix}.log" for suffix in ("", ".1")]
    assert len(list(report_dir.glob("output_mismatch.*.log"))) == 3
    assert all("Execution output compare finished: 1" in path.read_text() for path in replay_logs)
    assert all(path.read_bytes() == data for path, data in original_logs.items())

    unusable = root / "regular file"
    unusable.write_text("do not modify\n")
    blocked, blocked_log = run_driver(root, home, "Regression/FT02", "blocked", unusable / "child")
    assert "Cannot create Classic collection log" in blocked_log, blocked_log
    assert "DRIVER SCRIPT ERRORS" in blocked_log
    blocked_unit = blocked / "Regression/FT02"
    assert not (blocked_unit / "runtime_error").exists()
    assert not (blocked_unit / "runtime_error.o").exists()
    assert unusable.read_text() == "do not modify\n"

    return {
        "platform": f"{os.uname().sysname}/{os.uname().machine}",
        "verdicts_with_and_without_collection": {case: pair[1] for case, pair in cases.items()},
        "logs": "literal directory with spaces and brackets, commands and stage statuses retained",
        "replay": "two replays using the same PID retained separate logs and preserved prior logs",
        "blocked_log_directory": "setup reported failure before executing the compiler",
    }



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path, help="configured Classic installation")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-classic-collection-", dir="/tmp") as folder:
        evidence = check(args.classic_home.resolve(), Path(folder))
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
