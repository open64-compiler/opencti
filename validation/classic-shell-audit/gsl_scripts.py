"""Verify the Classic GSL histogram, bootstrap, and host detection contracts."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
GSL = ROOT / "cti_groups/Applications/gsl-1.14/Src"
EXPECTED = b"1 2 1\n2 3 2\n3 4 0\n4 5 1\n"


def run(args, cwd, env=None):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=15)


def executable(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def histogram(root):
    root.mkdir()
    retained = root / "saved comparison"
    retained.write_bytes(b"earlier evidence\n")
    old_output = root / "test.obs.1.tmp"
    old_output.symlink_to(retained)
    old_expected = root / "test.exp.1.tmp"
    old_expected.write_bytes(b"earlier expected output\n")
    executable(root / "gsl-histogram", """\
[ "$#" -eq 3 ] && [ "$1 $2 $3" = "1 5 4" ] || exit 3
IFS= read -r input
[ "$input" = '1 2 2.5 4' ] || exit 4
case "$SCENARIO" in
  wrong) printf 'incorrect output\\n'; exit 0 ;;
  exit7) printf 'fixture error\\n' >&2 ;;
esac
printf '1 2 1\\r\\n2 3 2\\r\\n3 4 0\\r\\n4 5 1\\r\\n'
case "$SCENARIO" in
  exit7) exit 7 ;;
  exit77) exit 77 ;;
esac
""")

    outcomes = {}
    for scenario in ("exit7", "exit77", "wrong", "pass"):
        before = {path.name for path in root.glob("gsl-histogram-check.*")}
        result = run([GSL / "test_gsl_histogram.sh"], root, {**os.environ, "SCENARIO": scenario})
        directories = {path.name for path in root.glob("gsl-histogram-check.*")}
        assert before <= directories, (scenario, before, directories)
        assert old_output.is_symlink() and retained.read_bytes() == b"earlier evidence\n"
        assert old_expected.read_bytes() == b"earlier expected output\n"
        if scenario == "pass":
            assert result.returncode == 0 and directories == before, result
            outcomes["crlf_output"] = "pass, with earlier evidence preserved"
            continue
        assert result.returncode == 1, result
        (name,) = directories - before
        evidence = root / name
        assert name.encode() in result.stderr, result
        assert (evidence / "input").read_bytes() == b"1 2 2.5 4\n"
        assert (evidence / "expected.out").read_bytes() == EXPECTED
        if scenario == "wrong":
            assert (evidence / "actual.out").read_bytes() == b"incorrect output\n"
            assert b"Output differs" in result.stderr
            outcomes["different_output"] = "failed, with normalized output retained"
        else:
            status = scenario.removeprefix("exit")
            assert f"exited with status {status}".encode() in result.stderr
            assert (evidence / "raw.out").read_bytes() == EXPECTED.replace(b"\n", b"\r\n")
            observed_stderr = b"fixture error\n" if scenario == "exit7" else b""
            assert (evidence / "stderr").read_bytes() == observed_stderr
            outcomes[f"program_exit_{status}"] = "failed, with raw output and stderr retained"
    return outcomes


def bootstrap(root):
    tools = root / "tools"
    tools.mkdir(parents=True)
    expected = ["libtoolize --automake", "aclocal", "autoheader", "automake --add-missing --gnu --force-missing",
                "autoconf"]
    for invocation in expected:
        name = invocation.split()[0]
        executable(tools / name, """\
printf '%s\\n' "${0##*/}${*:+ $*}" >> calls
if [ "${0##*/}" = "$STOP_AT" ]; then exit 7; fi
""")
    env = {**os.environ, "PATH": str(tools) + os.pathsep + os.defpath}
    log = root / "calls"
    outcomes = {}
    for index, invocation in enumerate(expected):
        tool = invocation.split()[0]
        log.write_text("")
        result = run([GSL / "autogen.sh"], root, {**env, "STOP_AT": tool})
        assert result.returncode == 7 and b"Now use ./configure" not in result.stdout, result
        assert log.read_text().splitlines() == expected[:index + 1]
        outcomes[tool] = "stopped at the failed step"
    log.write_text("")
    result = run([GSL / "autogen.sh"], root, {**env, "STOP_AT": ""})
    assert result.returncode == 0 and b"Now use ./configure" in result.stdout, result
    assert log.read_text().splitlines() == expected
    outcomes["success"] = "ran all five stages with original arguments"
    return outcomes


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
    outcomes = {}
    for machine in ("aarch64", "x86_64"):
        env = {**os.environ, "PATH": str(root) + os.pathsep + os.defpath, "FIXTURE_MACHINE": machine}
        guess = run([GSL / "config.guess"], root, env)
        triplet = f"{machine}-unknown-linux-gnu"
        assert (guess.returncode, guess.stdout.strip()) == (0, triplet.encode()), guess
        canonical = run([GSL / "config.sub", triplet], root)
        assert (canonical.returncode, canonical.stdout.strip()) == (0, triplet.encode()), canonical
        outcomes[machine] = triplet
    return outcomes


def campaign(root, jobs):
    work = root / "copy"
    shutil.copytree(GSL, work, symlinks=True)
    compiler = shutil.which("gcc")
    assert compiler
    opts = ["make", f"-j{jobs}", "-f", "Makefile.CTI", f"CC={compiler}", "GMAKEROOT=/usr/bin"]

    def make(target, *overrides):
        log = root / f"{target}.log"
        with log.open("wb") as stream:
            process = subprocess.run([*opts, target, *overrides], cwd=work, stdout=stream,
                                     stderr=subprocess.STDOUT, timeout=300)
        assert process.returncode == 0, (target, log.read_text(errors="replace").splitlines()[-40:])
        return log

    compile_log = make("compile", "APP_CONFIGFILE=./configure --disable-shared", "EXTRA_CFLAGS=-O0")
    configured = (work / "config.log").read_text(errors="replace")
    assert "checking build system type... aarch64-unknown-linux-gnu" in compile_log.read_text(errors="replace")
    assert "build='aarch64-unknown-linux-gnu'" in configured
    check = make("validate")
    assert any("PASS: test_gsl_histogram.sh" in line for line in check.read_text(errors="replace").splitlines())
    assert (work / "compare.results").read_bytes() == b""
    assert not list(work.glob("gsl-histogram-check.*"))

    cli = work / "gsl-histogram"
    cli.rename(work / "gsl-histogram.built")
    executable(cli, "printf '1 2 1\\n2 3 2\\n3 4 0\\n4 5 1\\n'\nexit 7\n")
    failure = run(["make", "--quiet", "check-TESTS"], work)
    assert failure.returncode != 0 and b"FAIL: test_gsl_histogram.sh" in failure.stdout, failure
    (evidence,) = work.glob("gsl-histogram-check.*")
    assert (evidence / "raw.out").read_bytes() == EXPECTED
    assert b"exited with status 7" in failure.stderr
    return {"build": "aarch64-unknown-linux-gnu", "make_check": "pass", "histogram": "pass",
            "compare_results": "empty", "failed_histogram_in_make": "reported failure and retained output"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", action="store_true", help="build and check the complete application on Linux ARM64")
    parser.add_argument("--jobs", type=int, default=4, help="make jobs for the full application check")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-gsl-shell-", dir="/tmp") as temp:
        root = Path(temp)
        results = {"platform": f"{os.uname().sysname}/{os.uname().machine}",
                   "histogram": histogram(root / "histogram"),
                   "bootstrap": bootstrap(root / "bootstrap"),
                   "host_detection": hosts(root / "hosts")}
        if args.campaign:
            results["classic_campaign"] = campaign(root / "campaign", args.jobs)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
