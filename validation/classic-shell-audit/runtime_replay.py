"""Verify Classic runtime output and core retention through saved regression recipes."""

import argparse
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from collection_scripts import FIXTURES, ROOT, run_driver, verdict


UNIT = "Regression/RuntimeReplay"
PROGRAM = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void dump(const char *name, const char *contents) {
    FILE *out = fopen(name, "w");
    if (!out || fputs(contents, out) == EOF || fclose(out) != 0)
        exit(86);
}

int main(void) {
    char mode[40];
    if (!fgets(mode, sizeof(mode), stdin))
        return 87;
    if (strcmp(mode, "cores\n") == 0 || strcmp(mode, "crash\n") == 0) {
        dump("core", "new unsuffixed core\n");
        dump("core.7", "new first PID core\n");
        dump("core.42", "new second PID core\n");
        if (strcmp(mode, "crash\n") == 0) {
            fputs("runtime failure\n", stderr);
            return 7;
        }
    }
    fputs("stdout: ", stdout);
    fputs(mode, stdout);
    fputs("stderr: ", stderr);
    fputs(mode, stderr);
    return 0;
}
"""


def prepare(root, home):
    group = root / "groups" / "Regression"
    unit = root / "groups" / UNIT
    source = unit / "Src"
    source.mkdir(parents=True)
    (unit / "Masters").mkdir()
    (root / "home").mkdir()
    options = (FIXTURES / "groups/Regression/tmconfig").read_text()
    (group / "tmconfig").write_text(options.replace(
        "FT01 FT02 FT03 FT03NoMaster", "RuntimeReplay",
    ))
    (unit / "tmconfig").write_text("RUN_TESTS_CHECK_CORE=true\n")

    for name, mode in {"passing": "original", "core_case": "cores", "failing": "crash", "padded": "original"}.items():
        (source / f"{name}.c").write_text(PROGRAM)
        # Each case gets a separate stdin file so several cases can run in one unit.
        input_name = f"{name}.txt"
        (source / input_name).write_text(f"{mode}\n")
        case_options = f"RUN_STDIN_INPUT={input_name}\n"
        expected = f"stdout: {mode}\nstderr: {mode}\n"
        suffix = "out"
        if name == "padded":
            case_options += "RUN_TESTS_PAD_OUTPUT=true\nRUN_TESTS_ECHO_EXIT=true\nOUTPUT_MASTER_SUFFIX=log\n"
            expected = f"\n{expected}\npadded exit status: 0\n"
            suffix = "log"
        (source / f"{name}.tmconfig").write_text(case_options)
        (unit / "Masters" / f"{name}.{suffix}").write_text(expected)

    saved, log = run_driver(root, home, UNIT, "saved", overrides={"DTM_USE_REAL_WORKDIR": "false"})
    verdicts = {name: verdict(saved, UNIT, name) for name in ("passing", "core_case", "failing", "padded")}
    assert verdicts == {
        "passing": "SuccessExec", "core_case": "ExecErr", "failing": "ExecErr", "padded": "SuccessExec",
    }, log
    return saved / UNIT, verdicts


def run_phase(work, case):
    return subprocess.run([work / f"{case}.run.sh"], cwd=work, capture_output=True, text=True, timeout=30)


def set_input(directory, case, value):
    input_file = directory / f"{case}.txt"
    input_file.unlink()
    input_file.write_text(value + "\n")


def archived_cores(work, case, kind="cores"):
    return sorted(
        path / kind for path in work.glob(f".{case}.run.*")
        if (path / kind).is_dir()
    )


def assert_cores(directory):
    assert {path.name: path.read_text() for path in directory.iterdir()} == {
        "core": "new unsuffixed core\n",
        "core.7": "new first PID core\n",
        "core.42": "new second PID core\n",
    }


def replay_output(root, saved):
    attempt = root / "reopened run"
    shutil.copytree(saved, attempt, symlinks=True)
    original = saved / "passing.out"
    original_bytes = original.read_bytes()
    stdout_evidence = root / "prior stdout"
    stderr_evidence = root / "prior stderr"
    stdout_evidence.write_text("old stdout\n")
    stderr_evidence.write_text("old stderr\n")

    output = attempt / "passing.out"
    output.unlink()
    output.symlink_to(original)
    stdout_link = attempt / "passing.out.1"
    stderr_link = attempt / "passing.out.2"
    stdout_link.symlink_to(stdout_evidence)
    os.link(stderr_evidence, stderr_link)

    set_input(attempt, "passing", "first replay")
    result = run_phase(attempt, "passing")
    assert result.returncode == 0, result
    assert original.read_bytes() == original_bytes, "runtime replay modified the linked original output"
    assert not output.is_symlink() and output.read_text() == "stdout: first replay\nstderr: first replay\n"

    retained = root / "copied output"
    output.rename(retained)
    os.link(retained, output)
    set_input(attempt, "passing", "second replay")
    result = run_phase(attempt, "passing")
    assert result.returncode == 0, result
    assert output.read_text() == "stdout: second replay\nstderr: second replay\n"
    assert retained.read_text() == "stdout: first replay\nstderr: first replay\n"
    assert stdout_link.is_symlink() and stdout_evidence.read_text() == "old stdout\n"
    assert stderr_link.samefile(stderr_evidence) and stderr_evidence.read_text() == "old stderr\n"
    assert not list(attempt.glob(".passing.run.*"))

    (attempt / "Results").mkdir()
    (attempt / "Results/padded.log").write_text("additional results\n")
    result = run_phase(attempt, "padded")
    assert result.returncode == 0, result
    assert (attempt / "padded.log").read_text() == (
        "\nstdout: original\nstderr: original\n\npadded exit status: 0\nadditional results\n"
    )


def blocked_replay(root, saved):
    attempt = root / "blocked output"
    shutil.copytree(saved, attempt, symlinks=True)
    output = attempt / "passing.out"
    prior = (saved / "passing.out").read_bytes()
    (attempt / "passing.txt").unlink()
    result = run_phase(attempt, "passing")
    assert result.returncode == 1 and "Cannot open runtime input or output files" in result.stderr, result
    assert output.read_bytes() == prior
    assert (attempt / "passing.result").read_text() == "DriverInternalError\n"

    (attempt / "passing.txt").write_text("attempt at blocked publication\n")
    executable = attempt / "passing"
    executable.unlink()
    executable.write_text("#!/bin/sh\nrm passing.out\nmkdir passing.out\nprintf 'program stdout\\n'\n")
    executable.chmod(0o755)
    previous, = attempt.glob(".passing.run.*")
    result = run_phase(attempt, "passing")
    assert result.returncode == 1 and "Cannot publish runtime output" in result.stderr, result
    assert (attempt / "passing.result").read_text() == "DriverInternalError\n"
    assert not list(output.iterdir())
    capture, = set(attempt.glob(".passing.run.*")) - {previous}
    assert (capture / "stdout").read_text() == "program stdout\n"
    assert (capture / "passing.out").read_text() == "program stdout\n"
    assert (saved / "passing.out").read_bytes() == prior


def replay_cores(root, saved):
    attempt = root / "core replay"
    shutil.copytree(saved, attempt, symlinks=True)

    for case in ("core_case", "failing"):
        initial, = archived_cores(saved, case)
        assert_cores(initial)

    assert not list(attempt.glob(".passing.run.*"))
    (attempt / "core").write_text("preexisting unsuffixed core\n")
    protected = root / "retained core target"
    protected.write_text("preexisting linked core\n")
    protected.chmod(0o600)
    os.link(protected, attempt / "core.7")
    (attempt / "core.8").symlink_to(protected)
    (attempt / "coreX9").write_text("lookalike\n")
    (attempt / "core.9.backup").write_text("backup\n")
    (attempt / "core.11").mkdir()
    set_input(attempt, "passing", "cores")
    result = run_phase(attempt, "passing")
    assert result.returncode == 9, result
    assert (attempt / "passing.result").read_text() == "ExecErr\n"
    new, = archived_cores(attempt, "passing")
    assert_cores(new)
    previous, = archived_cores(attempt, "passing", "previous-cores")
    assert (previous / "core").read_text() == "preexisting unsuffixed core\n"
    assert (previous / "core.7").samefile(protected)
    assert (previous / "core.8").is_symlink() and (previous / "core.8").readlink() == protected
    assert protected.read_text() == "preexisting linked core\n" and protected.stat().st_mode & 0o777 == 0o600
    assert (attempt / "coreX9").read_text() == "lookalike\n"
    assert (attempt / "core.9.backup").read_text() == "backup\n"
    assert (attempt / "core.11").is_dir()

    set_input(attempt, "passing", "crash")
    result = run_phase(attempt, "passing")
    assert result.returncode == 7, result
    assert (attempt / "passing.result").read_text() == "ExecErr\n"
    another, = set(archived_cores(attempt, "passing")) - {new}
    assert_cores(new)
    assert_cores(another)
    assert (attempt / "passing.out").read_text() == "runtime failure\n"

    set_input(attempt, "passing", "without a new core")
    result = run_phase(attempt, "passing")
    assert result.returncode == 0, result
    assert set(archived_cores(attempt, "passing")) == {new, another}


def kernel_core_replay(root, saved, classic_home, shared_debugger):
    """Generate Linux cores, then exercise Classic CGI and the React capture."""
    work = root / "kernel-work"
    attempt = work / UNIT
    attempt.parent.mkdir(parents=True)
    shutil.copytree(saved, attempt, symlinks=True)
    (work / "TMEnv").write_text('export EXT_TO_FE="c:CC"\n')
    executable = attempt / "passing"
    executable.unlink()
    executable.write_text("""#!/usr/bin/python3
import os
from pathlib import Path
import signal

for index in range(2):
    location = Path(f"child{index}")
    location.mkdir()
    child = os.fork()
    if child == 0:
        os.chdir(location)
        os.kill(os.getpid(), signal.SIGABRT)
        os._exit(99)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status) and os.WCOREDUMP(status), status
    raw_core = location / "core"
    if index == 0:
        original = location / "linked-original.elf"
        raw_core.rename(original)
        original.chmod(0o600)
        os.link(original, f"core.{child}")
    else:
        raw_core.rename(f"core.{child}")
""")
    executable.chmod(0o755)
    options = {}
    if shared_debugger:
        root.chmod(0o755)
        os.chown(attempt, 65534, 65534)
        options["user"] = 65534
        options["group"] = 65534
        options["extra_groups"] = []
    result = subprocess.run([attempt / "passing.run.sh"], cwd=attempt, capture_output=True,
                            text=True, timeout=30, **options)
    assert result.returncode == 9, (result, (attempt / "passing.out").read_text())
    archive, = archived_cores(attempt, "passing")
    cores = sorted(archive.glob("core.*"))
    assert len(cores) == 2
    original = attempt / "child0/linked-original.elf"
    assert original.stat().st_mode & 0o777 == 0o600
    assert all(not core.samefile(original) and core.stat().st_mode & 0o040 for core in cores)

    # Prove a second user in the same group can open both actual ELF dumps.
    if shared_debugger:
        options["user"] = 65533
    subprocess.run([
        sys.executable, "-c",
        "from pathlib import Path\n"
        "import sys\n"
        "for name in sys.argv[1:]:\n"
        "    with Path(name).open('rb') as core:\n"
        "        header = core.read(20)\n"
        "    assert header[:4] == b'\\x7fELF'\n"
        "    endian = 'little' if header[5] == 1 else 'big'\n"
        "    assert int.from_bytes(header[16:18], endian) == 4\n",
        *cores,
    ], check=True, **options)

    expected = {core.relative_to(attempt).as_posix() for core in cores}
    decoys = [
        archive.parent / "previous-cores/core",
        archive.parent / "previous-cores/core.33003",
        attempt / ".another.run.A1B2C3/cores/core",
        attempt / ".another.run.A1B2C3/cores/core.44004",
        archive / "core.55005.backup",
    ]
    for decoy in decoys:
        decoy.parent.mkdir(parents=True, exist_ok=True)
        decoy.write_bytes(b"decoy")
    (archive / "core.66006").symlink_to(cores[0])

    verify_core_views(root, classic_home, work, expected, options)


def verify_core_views(root, classic_home, work, expected, debugger_options):
    sys.path.insert(0, str(ROOT))
    from cti.classic_details import capture_case

    summary = root / "kernel-summary.log"
    test = UNIT + "/passing.c"
    raw = (f"TEST_WORK_DIR --> {work}\nVIEW --> fixture-view\n# END OF HEADER\n"
           f"# Total Number of EXECUTION FAILURES = 1\n{test}\n").encode()
    summary.write_bytes(raw)

    # Exercise the same capture function that supplies the existing React core list.
    pack = root / "kernel-pack"
    (pack / "objects").mkdir(parents=True)
    unit = work / UNIT
    dumps = [unit / name for name in sorted(expected)]
    (unit / "passing.c.file").symlink_to(dumps[0])
    shutil.copyfile(dumps[1], unit / "passing.renamed.log")
    args = ({"schedule": "runtime-fixture"}, str(summary), sha256(raw).hexdigest(), raw,
            {"test": test, "type": "EXECUTION FAILURES", "message": "core fixture"}, (work,), ())
    capture = capture_case(pack, *args)
    assert set(capture["cores"]) == expected, capture["cores"]
    digests = {sha256(path.read_bytes()).hexdigest() for path in dumps}
    assert not any((pack / "objects" / digest).exists() for digest in digests)
    assert {item["name"] for item in capture["artifacts"] if item["status"] == "core_excluded"} >= {
        "passing.c.file", "passing.renamed.log"}
    opted = root / "kernel-opt-in"
    (opted / "objects").mkdir(parents=True)
    retained = capture_case(opted, *args, include_cores=True)
    assert {item["name"] for item in retained["artifacts"] if item["object"] in digests} == expected
    for item in retained["artifacts"]:
        if item["role"] == "core":
            assert (opted / "objects" / item["object"]).read_bytes() == (unit / item["name"]).read_bytes()

    if debugger_options:
        # The capture's filesystem scan must also work under the shared debugger identity.
        paths = subprocess.check_output([
            sys.executable, "-B", "-c",
            "from pathlib import Path; from cti.classic_details import core_files; import sys; "
            "print('\\n'.join(core_files(Path(sys.argv[1]), 'passing')[0]))",
            str(work / UNIT),
        ], cwd=ROOT, text=True, **debugger_options)
        assert set(paths.splitlines()) == expected, paths

    # Deploy the checked-in CGI in a disposable web root with the configured Classic library.
    site = root / "kernel-site"
    page = site / "www/cgi-bin/chk_test_errors.cgi"
    page.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "www/cgi-bin" / page.name, page)
    for package in ("lib", "cti", "tools"):
        (site / package).symlink_to(ROOT / package, target_is_directory=True)
    env = {**os.environ, "CTI_HOME": str(classic_home), "CTI_LEGACY_ARTIFACT_ROOTS": str(root),
           "REQUEST_METHOD": "GET", "SCRIPT_NAME": f"/cgi-bin/{page.name}",
           "SERVER_NAME": "localhost", "SERVER_PORT": "80", "GATEWAY_INTERFACE": "CGI/1.1",
           "QUERY_STRING": urlencode({"log": str(summary), "arg": test})}
    response = subprocess.run([sys.executable, "-B", page], cwd=site, env=env, capture_output=True, text=True,
                              timeout=20, **debugger_options)
    assert response.returncode == 0 and "Software error" not in response.stdout, response
    listing, = [line for line in response.stdout.splitlines() if line.startswith("Core files: ")]
    assert set(unescape(listing.removeprefix("Core files: ")).split()) == expected, listing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    parser.add_argument("--kernel-cores", action="store_true", help="also verify two real Linux ELF cores")
    parser.add_argument("--shared-debugger", action="store_true",
                        help="use two same-group users for the real core smoke inside a root-run test container")
    args = parser.parse_args()
    if args.shared_debugger and (not args.kernel_cores or os.geteuid() != 0):
        parser.error("--shared-debugger requires --kernel-cores and a root-run test container")
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-classic-runtime-", dir="/tmp") as directory:
        root = Path(directory)
        saved, observed = prepare(root, args.classic_home)
        replay_output(root, saved)
        replay_cores(root, saved)
        blocked_replay(root, saved)
        if args.kernel_cores:
            kernel_core_replay(root, saved, args.classic_home.resolve(), args.shared_debugger)
    observed_evidence = {
        "platform": f"{os.uname().sysname}/{os.uname().machine}",
        "verdicts": observed,
        "output": "two saved replays replaced session output while preserving linked evidence and stream order",
        "compatibility": "preserved stdin, output padding, exit-status line and Results log append",
        "cores": "preserved three core-shaped files per attempt along with preexisting evidence and lookalike paths",
        "phase_status": "9 for fresh cores after exit 0, 7 for the program failure, 0 for a later core-free replay",
        "capture_errors": "reported missing input and blocked publication as DriverInternalError",
    }
    if args.kernel_cores:
        observed_evidence["kernel_cores"] = "Classic CGI and React capture listed two real ELF cores and ignored unrelated entries"
        observed_evidence["core_capture_policy"] = "linked and renamed dumps withheld by default, both original ELF cores available only with explicit opt-in"
        observed_evidence["linked_core"] = "archived a private copy of a real hard-linked ELF core and kept the original mode"
    if args.shared_debugger:
        observed_evidence["shared_debugger"] = "a second user in the worker group opened both real ELF cores"
    print(json.dumps(observed_evidence, indent=2))


if __name__ == "__main__":
    main()
