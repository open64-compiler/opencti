"""Verify the HMMER configuration, recursive Make recipes, and SQC status."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
HMMER = ROOT / "cti_groups/Applications/hmmer-2.3.2/Src"


def run(argv, cwd, env=None):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=15)


def executable(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def hosts(root):
    root.mkdir()
    executable(root / "uname", """\
case "$1" in
    -m) printf '%s\\n' "$FIXTURE_MACHINE" ;;
    -s) printf 'Linux\\n' ;;
    -r) printf '6.12.0\\n' ;;
    -v) printf 'fixture kernel\\n' ;;
    *) exit 1 ;;
esac
""")
    observed = {}
    for machine in ("aarch64", "x86_64"):
        env = {**os.environ, "PATH": str(root) + os.pathsep + os.defpath, "FIXTURE_MACHINE": machine}
        guess = run(["/bin/sh", HMMER / "config.guess"], root, env)
        canonical = f"{machine}-unknown-linux-gnu"
        assert (guess.returncode, guess.stdout.strip()) == (0, canonical.encode()), guess
        result = run(["/bin/sh", HMMER / "config.sub", canonical], root)
        assert (result.returncode, result.stdout.strip()) == (0, canonical.encode()), result
        observed[machine] = canonical
    short_form = run(["/bin/sh", HMMER / "config.sub", "aarch64-linux-gnu"], root)
    assert (short_form.returncode, short_form.stdout.strip()) == (0, b"aarch64-unknown-linux-gnu"), short_form
    observed["aarch64-linux-gnu"] = "aarch64-unknown-linux-gnu"
    return observed


def recursive_make(root):
    root.mkdir()
    shutil.copy2(HMMER / "Makefile.in", root / "Makefile")
    stages = ("squid-all", "squid-module", "src-all", "src-module", "testsuite-all")
    for component in ("squid", "src", "testsuite"):
        child = root / component
        child.mkdir()
        (child / "Makefile").write_text("".join(
            f"{target}:\n\t@printf '%s\\n' '{component}-{target}' >> ../events\n"
            f"\t@test \"$$STOP_AT\" != '{component}-{target}'\n"
            for target in ("all", "module")
        ))
    events = root / "events"
    observed = {}
    for index, stage in enumerate(stages):
        events.write_text("")
        result = run(["make", "all"], root, {**os.environ, "STOP_AT": stage})
        assert result.returncode != 0, (stage, result)
        assert events.read_text().splitlines() == list(stages[:index + 1]), (stage, events.read_text())
        observed[stage] = "failure propagated"
    events.write_text("")
    result = run(["make", "all"], root, {**os.environ, "STOP_AT": ""})
    assert result.returncode == 0 and events.read_text().splitlines() == list(stages), result
    observed["success"] = "all five steps in order"

    # If a recipe reaches a submake after cd fails, this stand-in records it
    # instead of recursively invoking the top-level target.
    tool = shutil.which("make")
    assert tool
    bin_dir = root / "tools"
    bin_dir.mkdir()
    stand_in = bin_dir / "make"
    executable(stand_in, 'printf "submake launched\\n" >> "$SUBMAKE_EVENTS"\n')
    submake_events = root / "submake-events"
    env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.defpath, "SUBMAKE_EVENTS": str(submake_events)}
    (root / "testsuite").rename(root / "saved-testsuite")
    result = run([tool, f"MAKE={stand_in}", "check"], root, env)
    assert result.returncode != 0 and not submake_events.exists(), result
    (root / "src").rename(root / "saved-src")
    result = run([tool, f"MAKE={stand_in}", "clean"], root, env)
    assert result.returncode != 0 and not submake_events.exists(), result
    observed["missing_directories"] = "check and clean stopped before submake"
    return observed


def validation(root):
    root.mkdir()
    tmp = root / "scratch"
    tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(tmp)}
    command = ["make", "-f", HMMER / "Makefile.CTI", "validate"]
    observed = {}
    for case in ("pass", "failed_exercise", "linked_marker", "earlier_difference"):
        work = root / case
        testsuite = work / "testsuite"
        testsuite.mkdir(parents=True)
        shutil.copy2(HMMER / "Makefile.in", work / "Makefile")
        shutil.copy2(HMMER / "testsuite/Makefile.in", testsuite / "Makefile")
        shutil.copy2(HMMER / "testsuite/sqc", testsuite)
        (testsuite / "exercises.sqc").write_text("0 exercise fixture @fixture@\n")
        executable(testsuite / "fixture",
                   "printf 'fixture diagnostic\\n' >&2\nexit 7\n" if case == "failed_exercise" else "exit 0\n")
        marker = work / "compare.results"
        if case == "linked_marker":
            outside = root / "retained-marker"
            outside.write_bytes(b"retained evidence")
            os.utime(outside, (1_600_000_000, 1_600_000_000))
            marker.symlink_to(outside)
        elif case == "earlier_difference":
            marker.write_bytes(b"retained difference\n")
        result = run(command, work, env)
        sqc_files = list(tmp.glob("sre*"))
        assert not sqc_files, (case, sqc_files)
        if case == "pass":
            assert result.returncode == 0 and marker.read_bytes() == b"", result
            assert b"All 1 exercises" in result.stdout, result
            os.utime(marker, (1_600_000_000, 1_600_000_000))
            repeated = run(command, work, env)
            assert repeated.returncode == 0 and marker.stat().st_mtime == 1_600_000_000, repeated
            observed[case] = "empty marker published and preserved on a repeated pass"
            continue
        assert result.returncode != 0, (case, result)
        if case == "failed_exercise":
            assert not marker.exists() and b"FAILED [nonzero code 7]" in result.stdout, result
            assert b"fixture diagnostics:\nfixture diagnostic\n" in result.stderr, result
            memtest = run([testsuite / "sqc", "-m", "2", "exercises.sqc", "."], testsuite, env)
            assert memtest.returncode == 1 and b"FAILED [nonzero code 7]" in memtest.stdout, memtest
            observed[case] = "returned failure with and without memory checking and recorded stderr"
        elif case == "linked_marker":
            assert marker.is_symlink() and outside.read_bytes() == b"retained evidence"
            assert outside.stat().st_mtime == 1_600_000_000
            observed[case] = "target content and timestamp preserved"
        else:
            assert marker.read_bytes() == b"retained difference\n"
            observed[case] = "prior verdict preserved"
    return observed


def runner_checks(root):
    root.mkdir()
    scratch = root / "temporary files"
    scratch.mkdir()
    env = {**os.environ, "TMPDIR": str(scratch)}
    suite = root / "cases.sqc"
    executable(root / "prepare", 'printf "prepared" > "$1"')
    executable(root / "consume", 'test "$(cat "$1")" = prepared')
    executable(root / "reject", "exit 3")
    executable(root / "leak", "echo '| bytes | 24 | 12 | 12 |' >&2")
    command = [HMMER / "testsuite/sqc", "2", suite, root]
    suite.write_text("1 exercise leaked @leak@")
    leak = run([command[0], "-m", *command[1:]], root, env)
    assert leak.returncode == 1 and b"leak, 12 bytes" in leak.stdout, leak
    for case, records, status, expected in (
        ("shared input", "1 prep build @prepare@ %OPT.HMM%\n"
                         "2 exercise read @consume@ %OPT.HMM%\n"
                         "3 exercise skipped @missing@", 0, b"All 1 exercises"),
        ("prep failure", "1 prep build @reject@\n1 exercise skipped @missing@", 1, b"prep build failed"),
        ("continued", "1 exercise bad @reject@\n1 exercise good @prepare@ %OUT%",
         1, b"1 of 2 exercises"),
        ("missing binary", "1 exercise missing @missing@", 1, b"missing executable"),
        ("empty selection", "3 exercise skipped @missing@", 1, b"no exercises selected"),
    ):
        suite.write_text(records)
        result = run(command, root, env)
        assert result.returncode == status and expected in result.stdout + result.stderr, (case, result)
        assert not list(scratch.glob("hmmer-sqc-*")), case


def campaign(root, jobs):
    work = root / "copy"
    shutil.copytree(HMMER, work, symlinks=True)
    env = {**os.environ, "LC_ALL": "C"}
    command = ["make", f"-j{jobs}", "-f", "Makefile.CTI"]

    def make(target):
        log = root / f"{target}.log"
        with log.open("wb") as stream:
            result = subprocess.run([*command, target], cwd=work, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, timeout=240)
        output = log.read_text(errors="replace")
        assert result.returncode == 0, (target, output.splitlines()[-45:])
        return output

    compiled = make("compile")
    build = f"{os.uname().machine}-unknown-linux-gnu"
    assert f"checking build system type... {build}" in compiled
    checked = make("validate")
    summary = re.search(r"^All (\d+) exercises at level <= 2 passed\.$", checked, flags=re.MULTILINE)
    assert summary and int(summary[1]) == 120, checked.splitlines()[-30:]
    assert (work / "compare.results").read_bytes() == b""
    return {"build": build, "exercises_passed": int(summary[1]), "compare_results": "empty"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", action="store_true", help="build and check the complete application on Linux ARM64 or x86-64")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-hmmer-shell-", dir="/tmp") as folder:
        root = Path(folder)
        runner_checks(root / "runner")
        result = {"platform": f"{os.uname().sysname}/{os.uname().machine}",
                  "host_detection": hosts(root / "hosts"),
                  "recursive_make": recursive_make(root / "build"),
                  "classic_verdict": validation(root / "validation")}
        if args.campaign:
            result["campaign"] = campaign(root / "campaign", args.jobs)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
