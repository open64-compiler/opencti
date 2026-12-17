"""Exercise three Classic shell entry points without contacting a worker."""

import argparse
import errno
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from collection_scripts import FIXTURES, ROOT, run_driver, verdict


def run(args, cwd, env=None):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


def options(root, home):
    root.mkdir()
    (root / "home").mkdir()
    source = root / "base 'opts'.opt"
    extra = root / "extra settings.opt"
    source.write_text(
        "# Korn shell syntax and existing Classic unexported compatibility fields.\n"
        "integer counter=7\nexport FIXTURE_COUNTER=$counter\n"
        "export FIXTURE_VALUE='source = [literal]'\n"
        "export FIXTURE_LINES=$(printf 'first\\nFAKE_ENV_KEY=still a value')\n"
        "unset FIXTURE_REMOVE\n"
        "TEST_WORK_DIR='work with spaces'\nLOG='log with spaces'\ncd /\n"
    )
    extra.write_text(
        "export FIXTURE_VALUE=\"${FIXTURE_VALUE} via extra\"\n"
        "[ \"$FIXTURE_LINES\" = \"$(printf 'first\\nFAKE_ENV_KEY=still a value')\" ] || return 20\n"
        "[ -z \"${FAKE_ENV_KEY:-}\" ] || return 21\n"
        "export FIXTURE_LINES_CHECK=preserved\n"
    )
    original = root / "retained evidence"
    original.write_text("previous environment\n")
    target = root / "saved 'env'"
    target.hardlink_to(original)
    env = {**os.environ, "HOME": str(root / "home"), "CTI_HOME": str(home), "FIXTURE_REMOVE": "remove me"}
    capture = [home / "Scripts/saveOpt2Env", source.name, target.name]
    result = run(capture, root, env)
    assert result.returncode == 0, result
    dumped = target.read_text()
    assert target.stat().st_mode & 0o777 == 0o600
    assert "FIXTURE_COUNTER=7\n" in dumped and "FIXTURE_VALUE=source = [literal]\n" in dumped
    assert "TEST_WORK_DIR=work with spaces\n" in dumped and "LOG=log with spaces\n" in dumped
    assert "FIXTURE_REMOVE=" not in dumped and original.read_text() == "previous environment\n"

    bad = root / "bad options.opt"
    bad.write_text("export FIXTURE_VALUE=discarded\nprintf 'fixture source failure\\n' >&2\nreturn 17\n")
    failure = run([capture[0], bad.name, target.name], root, env)
    assert failure.returncode == 17 and "fixture source failure" in failure.stderr, failure
    assert target.read_text() == dumped
    bad.write_text("exit 0\n")
    failure = run([capture[0], bad.name, target.name], root, env)
    assert failure.returncode == 1 and target.read_text() == dumped, failure
    bad.write_text("set -e\nfalse\nprintf 'unexpected continuation\\n'\n")
    failure = run([capture[0], bad.name, target.name], root, env)
    assert failure.returncode == 1 and "unexpected continuation" not in failure.stdout, failure
    assert target.read_text() == dumped and not list(root.glob(".cti-options.*"))

    command = ["/usr/bin/perl", home / "bin/TM.pl", "-nod", "-nomail",
               "-px", f"CTI_GROUPS={FIXTURES / 'groups'}", "-px", "SELECTIONS=Regression/FT03",
               "-f", source.name, "-xf", extra.name, "test_setting"]
    result = run(command, root, env)
    assert result.returncode == 0, result
    assert "FIXTURE_VALUE=source = [literal] via extra" in result.stdout, result
    assert "FIXTURE_REMOVE=" not in result.stdout and "FIXTURE_LINES_CHECK=preserved" in result.stdout
    extra.write_text("export FIXTURE_VALUE=discarded\nreturn 19\n")
    result = run(command, root, env)
    assert result.returncode != 0 and "exited with status 19" in result.stderr, result
    assert "FIXTURE_VALUE=discarded" not in result.stdout


def limiter(root):
    root.mkdir()
    tool = root / "copied limiter 'site'"
    tool.mkdir()
    for name in ("limit", "limit.pl", "killtree.pl"):
        shutil.copy2(ROOT / "Scripts" / name, tool)
    command = root / "program with spaces"
    executable(command, """#!/usr/bin/python3
import json
import sys
print(json.dumps(sys.argv[1:]))
sys.exit(23)
""")
    args = ["a b", "", "quote's [literal]", r"\$HOME *", "left=right"]
    base = ["/bin/dash", tool / "limit"]
    observed = run([*base, "-q", command, *args], root)
    assert observed.returncode == 23 and json.loads(observed.stdout) == args, observed
    assert "Unknown" not in observed.stderr
    observed = run([*base, "-q", "/bin/sh", "-c", 'printf "%s\\n" "$1"', "sh", "explicit shell"], root)
    assert observed.returncode == 0 and observed.stdout == "explicit shell\n", observed
    assert run([*base, "-q", root / "missing command"], root).returncode == 1
    assert run([*base, "-invalid"], root).returncode == 143

    writer = root / "size check"
    executable(writer, f"""#!/usr/bin/python3
import errno
import signal
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
try:
    with open('bounded.data', 'wb', buffering=0) as output:
        output.write(b'x' * 65536)
        output.write(b'x')
except OSError as error:
    if error.errno == {errno.EFBIG}:
        raise SystemExit(7)
    raise
""")
    bounded = run([*base, "-q", "-f4", writer], root)
    assert bounded.returncode == 7 and 0 < (root / "bounded.data").stat().st_size <= 4096, bounded
    sleeper = root / "sleep group"
    executable(sleeper, """#!/usr/bin/python3
from pathlib import Path
import subprocess
p = subprocess.Popen(['/bin/sleep', '20'])
Path('child.pid').write_text(str(p.pid))
p.wait()
""")
    for mode in ("-p", "-P"):
        outcome = run([*base, "-q", mode, "-s1", sleeper], root)
        assert outcome.returncode in {-signal.SIGALRM, 128 + signal.SIGALRM}, outcome
        pid = (root / "child.pid").read_text()
        stat = Path(f"/proc/{pid}/stat")
        try:
            state = stat.read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            state = "gone"
        assert state in {"gone", "Z"}, (mode, state)


def remote_mock(client, argv):
    root = Path(os.environ["CROSS_FIXTURE"])
    mode = os.environ["CROSS_MODE"]
    worker = root / "worker"
    assert argv[:3] == (["-n", "-o", "ConnectTimeout=200"] if client == "ssh" else
                        ["-prq", "-o", "ConnectTimeout=200"]), argv
    assert argv[3:6] == ["-o", "BatchMode=yes", "--"], argv
    args = argv[6:]

    def worker_path(remote):
        path = PurePosixPath(remote)
        assert path.parts[:2] == ("/", "tmp") and re.fullmatch(r"opencti-cross\.[A-Za-z0-9]{8}", path.parts[2]), path
        assert ".." not in path.parts
        return worker.joinpath(*path.parts[2:])

    if client == "ssh":
        assert len(args) == 2 and args[0] == "fixture-user@worker", args
        command = shlex.split(args[1])
        if command == ["umask", "077;", "mktemp", "-d", "/tmp/opencti-cross.XXXXXXXX"]:
            if mode == "invalid-lease":
                print("/tmp/foreign")
                return 0
            if mode == "offline":
                return 255
            # Uppercase hex is within the worker directory contract.
            index = len(list(worker.glob("opencti-cross.*")))
            workspace = worker / f"opencti-cross.{index:08X}"
            workspace.mkdir(mode=0o700)
            print("/tmp/" + workspace.name)
            return 0
        if command[0] == "rm":
            assert command[1] == "-rf" and len(command) == 3, command
            exact = worker_path(command[2])
            assert exact.parent == worker
            if mode == "cleanup-error":
                return 1
            shutil.rmtree(exact)
            return 0
        assert command[0] == "cd" and command[2:] == ["&&", "/bin/sh", "./collect.sh"], command
        if mode == "execution-loss":
            return 255
        return run(["/bin/sh", "./collect.sh"], worker_path(command[1])).returncode

    def resolve(value):
        if value.startswith("fixture-user@worker:"):
            return worker_path(value.split(":", 1)[1])
        return Path(value)

    uploading = args[-1].startswith("fixture-user@worker:")
    if uploading:
        assert [Path(value).name for value in args[:-1]] == ["case", "worker.sh", "collect.sh"]
        if mode == "upload-error":
            return 1
    else:
        assert len(args) == 2 and args[0].startswith("fixture-user@worker:") and args[0].endswith("/result"), args
    destination = resolve(args[-1])
    assert destination.is_dir()
    for value in args[:-1]:
        source = resolve(value)
        target = destination / source.name
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target)
    if not uploading and mode == "download-error":
        return 1  # Deliberately leave a candidate copy after the failed transfer.
    return 0


def mock_environment(root):
    worker = root / "worker"
    worker.mkdir()
    existing = worker / "foreign"
    existing.mkdir()
    (existing / "evidence").write_text("existing worker evidence\n")
    tools = root / "mock tools"
    tools.mkdir()
    for client in ("ssh", "scp"):
        executable(tools / client, f"#!/bin/sh\nexec /usr/bin/python3 -B {shlex.quote(__file__)} --mock {client} \"$@\"\n")
    return {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "CROSS_FIXTURE": str(root), "CROSS_MODE": "normal"}


def cross_replay(root, home, host_os):
    root.mkdir()
    env = mock_environment(root)
    local = root / "local replay 'copy'"
    local.mkdir()
    (local / "nested").mkdir()
    stdin = "stdin 'quoted'.txt"
    (local / stdin).write_text("saved stdin\n")
    (local / "nested/data").write_text("saved auxiliary input\n")
    instructions = local / "instructions"
    instructions.write_text("normal")
    (local / "sample.iter_2.env").write_text("export CTI_RUN_HOSTNAME=fixture-user@worker\n")
    executable(local / "sample.elf", """#!/usr/bin/python3
import errno
from pathlib import Path
import signal
import sys
assert sys.argv[1:] == ["value with spaces", "quote's [literal]"], sys.argv
assert sys.stdin.read() == "saved stdin\\n"
assert Path("nested/data").read_text() == "saved auxiliary input\\n"
print("worker stdout")
print("worker stderr", file=sys.stderr)
scenario = Path("instructions").read_text()
if scenario == "bounded":
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    try:
        with Path("bounded.bin").open("wb", buffering=0) as output:
            output.write(b"x" * 65536)
            output.write(b"x")
    except OSError as error:
        if error.errno == errno.EFBIG:
            sys.exit(11)
        raise
    sys.exit(99)
if scenario == "failure":
    Path("core").write_bytes(b"first core fixture")
    Path("core.77").write_bytes(b"second core fixture")
    sys.exit(7)
""")
    settings = {**env, "CTI_HOME": str(home), "CTI_SHELL": "/bin/bash", "CTI_TOOLDIR": "/bin",
                "NATIVE_TESTING": "false", "CTI_COMPILE_HOST_OS": host_os, "CTI_RUN_HOST_OS": "Linux",
                "RUN_TESTS_CHECK_EXIT": "true", "RUN_TESTS_CHECK_CORE": "true", "RUN_TESTS_ECHO_EXIT": "true",
                "RUN_TESTS_EXEC_EXTENSION": "elf", "FILESIZE_LIMIT": "3", "TIME_LIMIT": "1",
                "RUN_STDIN_INPUT": stdin, "TEST_AUXFILES": "nested/data instructions"}
    recipe = "sample.iter_2.run.sh"
    generation = run(["/usr/bin/perl", "-I", str(home / "Scripts/drivers/lib"), "-MregressionDriver", "-e",
                      'regressionDriver::generateRunScript($ARGV[0], "sample", "sample.log", '
                      '"./sample.iter_2.env", $ARGV[1])', recipe, shlex.join(["value with spaces", "quote's [literal]"])],
                     local, settings)
    assert generation.returncode == 0, generation
    old_output = root / "original output"
    old_output.write_text("saved original\n")
    (local / "sample.log").symlink_to(old_output)
    result = run(["/bin/bash", local / recipe], local, env)
    assert result.returncode == 0, result
    assert old_output.read_text() == "saved original\n"
    output = local / "sample.log"
    assert output.read_text() == "worker stdout\nworker stderr\nsample exit status: 0\n"
    assert not list((root / "worker").glob("opencti-cross.*"))
    assert not list(local.glob(".cti-cross.*"))

    first_output = root / "first replay output"
    output.rename(first_output)
    output.hardlink_to(first_output)
    instructions.write_text("failure")
    result = run(["/bin/bash", local / recipe], local, env)
    assert result.returncode == 7, result
    assert (local / "sample.result").read_text() == "ExecErr\n"
    assert output.read_text().endswith("sample exit status: 7\n")
    assert first_output.read_text().endswith("sample exit status: 0\n") and not output.samefile(first_output)
    capture, = local.glob(".sample.run.*/cores")
    assert sorted(p.name for p in capture.iterdir()) == ["core", "core.77"]
    failure_worker, = (root / "worker").glob("opencti-cross.*")
    assert failure_worker.is_dir() and "Worker evidence retained" in result.stderr

    if host_os == "Windows":
        # Use an odd number of blocks to distinguish 512-byte units from
        # the 1024-byte units used by Bash outside POSIX mode.
        instructions.write_text("bounded")
        result = run(["/bin/bash", local / recipe], local, env)
        assert result.returncode == 11, result
        assert (local / "sample.result").read_text() == "ExecErr\n"
        limited, = (root / "worker").glob("opencti-cross.*/case/bounded.bin")
        assert limited.stat().st_size == 3 * 512, limited.stat()

    before = output.read_bytes()
    for mode in ("invalid-lease", "offline", "upload-error", "execution-loss", "download-error", "cleanup-error"):
        error_env = {**env, "CROSS_MODE": mode}
        if mode == "cleanup-error":
            instructions.write_text("normal")
        result = run(["/bin/bash", local / recipe], local, error_env)
        assert result.returncode == 1 and (local / "sample.result").read_text() == "DriverInternalError\n", result
        if mode != "cleanup-error":
            assert output.read_bytes() == before, result
        else:
            assert "Could not remove worker directory" in result.stderr, result
    assert (root / "worker/foreign/evidence").read_text() == "existing worker evidence\n"
    assert old_output.read_text() == "saved original\n"


def cross_campaign(root, home, host_os):
    root.mkdir()
    env = mock_environment(root)
    unit = "Regression/CrossAudit"
    group = root / "groups/Regression"
    source = group / "CrossAudit/Src"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    options_text = (FIXTURES / "groups/Regression/tmconfig").read_text()
    (group / "tmconfig").write_text(options_text.replace("FT01 FT02 FT03 FT03NoMaster", "CrossAudit"))
    (source / "hello.c").write_text('#include <stdio.h>\nint main(void) { puts("mock worker ran"); return 0; }\n')
    for status in (142, 143):
        (source / f"exit{status}.c").write_text(f"int main(void) {{ return {status}; }}\n")
    (source / "timeout.c").write_text('#include <unistd.h>\nint main(void) { sleep(20); return 0; }\n')
    (source.parent / "tmconfig").write_text("LIMIT_OPTIONS=-s3\n")
    masters = source.parent / "Masters"
    masters.mkdir()
    (masters / "hello.out").write_text("mock worker ran\n")
    (masters / "timeout.out").touch()
    saved, log = run_driver(root, home, unit, "saved", overrides={
        "PATH": env["PATH"], "CROSS_FIXTURE": env["CROSS_FIXTURE"], "CROSS_MODE": "normal",
        "CTI_RUN_HOSTNAME": "fixture-user@worker", "CTI_COMPILE_HOST_OS": host_os,
        "CTI_RUN_HOST_OS": "Linux", "NATIVE_TESTING": "false", "TIME_LIMIT": "1",
    })
    assert verdict(saved, unit, "hello") == "SuccessExec", log
    for status in (142, 143):
        assert verdict(saved, unit, f"exit{status}") == "ExecErr", log
    assert verdict(saved, unit, "timeout") == "LongExec", log
    worker = root / "worker"
    statuses = {path.read_text().strip() for path in worker.glob("opencti-cross.*/result/status")}
    assert statuses == {"142", "143"}, statuses
    assert not list((saved / unit).glob(".cti-hook-status.*"))
    assert (saved / unit / "hello.out").read_text() == "mock worker ran\n"
    reopened = root / "relocated campaign"
    shutil.copytree(saved / unit, reopened, symlinks=True)
    result = run(["/bin/bash", reopened / "hello.run.sh"], reopened, env)
    assert result.returncode == 0 and (reopened / "hello.out").read_text() == "mock worker ran\n", result
    assert (saved / unit / "hello.out").read_text() == "mock worker ran\n"
    assert {path.read_text().strip() for path in worker.glob("opencti-cross.*/result/status")} == statuses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-classic-three-paths-", dir="/tmp") as folder:
        root = Path(folder)
        home = args.classic_home.resolve()
        options(root / "options", home)
        limiter(root / "limiter")
        cross_replay(root / "windows", home, "Windows")
        cross_replay(root / "hpux", home, "HP-UX")
        for host_os in ("Windows", "HP-UX"):
            cross_campaign(root / f"campaign-{host_os}", home, host_os)
    print(json.dumps({
        "platform": f"{os.uname().sysname}/{os.uname().machine}",
        "options": "real TM -f and -xf, multiline Korn shell exports, failed source rejected, prior snapshot retained",
        "limiter": "POSIX launch, literal argv and explicit shell, bounded file output, group and tree timeout",
        "cross_host": "both Windows/HP-UX routes staged saved inputs, preserved linked output and two core files",
        "cross_failures": "invalid lease, unavailable worker, transfer, execution and cleanup failures stayed scoped",
        "cross_campaign": "real Classic regression compared collected output against its master and replayed from a relocated copy",
        "cross_exit_status": "both host routes kept ExecErr for worker exits 142 and 143, and LongExec for a real timeout",
        "windows_file_limit": "FILESIZE_LIMIT=3 bounded a 64 KiB write to exactly 1536 bytes on the worker",
    }, indent=2))


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--mock":
        sys.exit(remote_mock(sys.argv[2], sys.argv[3:]))
    main()
