"""Check Classic application hook and negative runtime verdicts in isolation."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from collection_scripts import FIXTURES, ROOT, run_driver, verdict
from remote_recipes import GENERATOR, executable, fixture


def saved_run(path, work):
    return subprocess.run([path], cwd=work, capture_output=True, text=True, timeout=30)


def negative_runtime(root, home):
    groups = root / "groups"
    shutil.copytree(FIXTURES / "groups/Regression", groups / "Regression")
    src = groups / "Regression/NegativeRuntime/Src"
    src.mkdir(parents=True)
    (src.parent / "tmconfig").write_text("RUN_TESTS_NEG=true\nRUN_TESTS_ECHO_EXIT=true\n")
    (src / "unexpected_pass.c").write_text('int main(void) { return 0; }\n')
    (src / "expected_failure.c").write_text('int main(void) { return 7; }\n')
    (root / "home").mkdir()
    unit = "Regression/NegativeRuntime"
    results, driver_log = run_driver(root, home, f"{unit} Regression/FT02", "regression")
    observed = {case: verdict(results, unit, case) for case in ("unexpected_pass", "expected_failure")}
    assert observed == {"unexpected_pass": "ExecBadPass", "expected_failure": "SuccessExec"}, (observed, driver_log)
    assert verdict(results, "Regression/FT02", "runtime_error") == "ExecErr"
    assert "unexpected_pass exit status: 0" in (results / unit / "unexpected_pass.out").read_text()
    assert "expected_failure exit status: 7" in (results / unit / "expected_failure.out").read_text()
    negative = saved_run("./unexpected_pass.run.sh", results / unit)
    positive = saved_run("./runtime_error.run.sh", results / "Regression/FT02")
    assert negative.returncode == 1 and positive.returncode == 7, (negative, positive)
    assert verdict(results, unit, "unexpected_pass") == "ExecBadPass"
    return {**observed, "ordinary_nonzero": "ExecErr with phase status 7"}


def hook_controls(root, home):
    src = root / "groups/Applications/Hook/Src"
    src.mkdir(parents=True)
    (root / "home").mkdir()
    (src.parent.parent / "tmconfig").write_text(
        "UNIT_DRIVER=application.pl\nTIME_LIMIT=1\n")
    generator = root / "generator.sh"
    (src.parent / "tmconfig").write_text(f"APPLICATION_RUN_HOOK={generator}\n")
    executable(generator, """\
cat > "$2" <<'RUN'
#!/bin/sh
mode=pass
if [ -f hook-mode ]; then mode=$(cat hook-mode); fi
case "$mode" in
    pass) : > compare.results ;;
    mismatch) printf 'new mismatch\\n' > compare.results ;;
    fail) printf 'hook diagnostic\\n' >&2; exit 19 ;;
    fail_with_marker) printf 'hook failure detail\\n' > compare.results; exit 19 ;;
    no_marker) exit 0 ;;
    linked_new_marker) ln -s linked-target compare.results ;;
esac
RUN
""")
    (src / "Makefile").write_text(".PHONY: compile validate\ncompile:\n\t@:\nvalidate:\n\t@: > compare.results\n")
    starting, _ = run_driver(root, home, "Applications/Hook", "initial")
    original = starting / "Applications/Hook"
    assert verdict(starting, "Applications/Hook", "Hook") == "SuccessExec"
    old_marker = original / "compare.results"
    assert old_marker.read_bytes() == b""
    cases = {
        "pass": (0, "SuccessExec", b""),
        "mismatch": (1, "DiffPgmOut", b"new mismatch\n"),
        "fail": (1, "ExecErr", None),
        "fail_with_marker": (1, "ExecErr", b"hook failure detail\n"),
        "no_marker": (1, "ExecErr", None),
        "linked_new_marker": (1, "ExecErr", None),
    }
    outcomes = {}
    for mode, (status, tag, content) in cases.items():
        work = root / mode
        shutil.copytree(original, work, symlinks=True)
        prior = work / "compare.results"
        saved_bytes = b"" if mode in {"fail", "no_marker"} else b"prior mismatch\n"
        prior.write_bytes(saved_bytes)
        prior.chmod(0o640)
        (work / "hook-mode").write_text(mode + "\n")
        if mode == "linked_new_marker":
            (work / "linked-target").write_bytes(b"")
        run = saved_run("./Hook.sh", work)
        assert run.returncode == status and (work / "Hook.result").read_text().strip() == tag, (mode, run)
        retained, = work.glob(".cti-previous-compare.*/compare.results")
        assert retained.read_bytes() == saved_bytes and retained.stat().st_mode & 0o777 == 0o640, mode
        if mode == "linked_new_marker":
            assert prior.is_symlink() and (work / "linked-target").read_bytes() == b""
        elif content is None:
            assert not prior.exists()
        else:
            assert prior.read_bytes() == content, mode
        if mode.startswith("fail"):
            assert "Application run hook exited with status 19" in run.stderr, run
        outcomes[mode] = tag
    linked = root / "linked_old_marker"
    shutil.copytree(original, linked, symlinks=True)
    target = root / "retained-outside-workspace"
    target.write_bytes(b"original evidence")
    marker = linked / "compare.results"
    marker.unlink()
    marker.symlink_to(target)
    run = saved_run("./Hook.sh", linked)
    assert run.returncode == 1 and (linked / "Hook.result").read_text().strip() == "ExecErr", run
    assert "Cannot preserve nonregular comparison marker" in run.stderr
    assert marker.is_symlink() and target.read_bytes() == b"original evidence"
    outcomes["linked_old_marker"] = "ExecErr with external target preserved"
    assert old_marker.read_bytes() == b"" and (original / "Hook.result").read_text().strip() == "SuccessExec"
    return outcomes


def perf_mock(root, home):
    root.mkdir()
    selections = {"success": "SuccessExec", "mismatch": "DiffPgmOut", "collect-failure": "ExecErr"}
    for scenario, expected in selections.items():
        work = root / scenario
        _, mock_env = fixture(work, scenario)
        (work / "home").mkdir()
        perf = work / "groups/Perf"
        shutil.copytree(ROOT / "cti_groups/Perf", perf, symlinks=True)
        if scenario == "mismatch":
            (perf / "ex1/Src/data/ref/output/ex1.out").write_text("different fixture baseline\n")
        options = {
            "APPLICATION_RUN_HOOK": str(GENERATOR),
            "CTI_TARGET_OS": "Linux",
            "REAL_HARDWARE_MACHINE": "mock-worker",
            "REAL_HARDWARE_DISABLE_LOCKING": "true",
            "REAL_HARDWARE_REMOTE_SHELL": mock_env["REAL_HARDWARE_REMOTE_SHELL"],
            "REAL_HARDWARE_COPY": mock_env["REAL_HARDWARE_COPY"],
        }
        with patch.dict(os.environ, {key: value for key, value in mock_env.items() if key.startswith("MOCK_")}):
            results, driver_log = run_driver(work, home, "Perf/ex1", "perf", overrides=options)
        unit = results / "Perf/ex1"
        assert verdict(results, "Perf/ex1", "ex1") == expected, (scenario, driver_log)
        assert (unit / "real_hardware.out").is_file(), scenario
        compare = (unit / "compare.results").read_bytes()
        assert bool(compare) == (scenario != "success"), (scenario, compare)
        if scenario == "collect-failure":
            assert "Cannot collect time.out" in (unit / "compare.results").read_text()
            assert "Application run hook exited with status 1" in driver_log
    return selections


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-validation-verdicts-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "negative_runtime": negative_runtime(root / "negative", args.classic_home),
            "application_hook": hook_controls(root / "application", args.classic_home),
            "perf_mock_worker": perf_mock(root / "perf", args.classic_home),
        }
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
