"""Exercise the Classic SSH and performance recipes without a network worker."""

import gzip
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
RSH = ROOT / "dtm/bin/rsh.py"
GENERATOR = ROOT / "Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh"
TOOLS = ROOT / "cti_groups/Perf/bin/run_utils"


def run(argv, cwd, env, *, start_new_session=False):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=30,
                          start_new_session=start_new_session)


def executable(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def mock(role, argv):
    root = Path(os.environ["MOCK_ROOT"])
    scenario = os.environ["MOCK_SCENARIO"]
    worker = root / "worker"
    lock = root / "active-lock"

    def event(*fields):
        with (root / "events.jsonl").open("a") as log:
            log.write(json.dumps(fields) + "\n")

    def remote_path(value):
        path = PurePosixPath(value)
        assert len(path.parts) >= 3 and path.parts[:2] == ("/", "tmp"), path
        assert path.parts[2].startswith("opencti-") and ".." not in path.parts, path
        return worker.joinpath(*path.parts[2:])

    if role == "getlock":
        event("getlock", *argv)
        assert argv[0] == os.environ["REAL_HARDWARE_MACHINE"] and len(argv) == 3, argv
        assert argv[1].startswith("-info=opencti-ex1-") and argv[2] == "-waittime=8", argv
        if scenario in {"denied", "cancel-denial"}:
            if scenario == "cancel-denial":
                cancel_recipe_group()
            return 1
        with lock.open("x") as file:
            file.write("mock-worker")
        if scenario == "cancel-grant":
            cancel_recipe_group()
        print("mock-worker")
        return 0

    if role == "releaselock":
        event("releaselock", *argv)
        assert argv == ["mock-worker"] and lock.read_text() == argv[0], argv
        if scenario == "release-failure":
            return 1
        lock.unlink()
        return 0

    if role in {"ssh", "remsh"}:
        if role == "ssh":
            assert argv[:2] == ["-n", "--"] and len(argv) == 4, argv
            host, line = argv[2:]
        else:
            assert len(argv) == 3 and argv[1] == "-n", argv
            host, line = argv[0], argv[2]
        args = shlex.split(line)
        event(role, host, *args)
        if host == "mock-clock":
            assert args == ["/bin/date"], args
            print("fixture clock")
            return 0
        assert host == "mock-worker", host
        if scenario == "wrapper":
            return subprocess.call(["/bin/sh", "-c", line], cwd=worker)
        if args[0] == "/bin/mkdir" and "-m" in args and scenario == "collision":
            existing = remote_path(args[-1])
            existing.mkdir()
            (existing / "foreign-evidence").write_text("untouched")
            return 1
        if args[0] == "/bin/rm" and scenario == "cleanup-failure":
            return 1
        assert args[0] in {"/bin/mkdir", "/bin/rm", "/bin/ln", "/bin/chmod", "/bin/sh"}, args
        mapped = [str(remote_path(arg)) if arg.startswith("/tmp/") else arg for arg in args]
        if args[0] == "/bin/rm":
            assert len(mapped) == 3 and Path(mapped[-1]).parent == worker, mapped
        if args[0] == "/bin/sh":
            assert args[1:4] == ["-c", 'cd "$1" && exec ./remote-run.sh', "sh"], args
        return subprocess.call(mapped, cwd=worker)

    assert role in {"scp", "rcp"}, role
    event(role, *argv)
    if argv[0] == "-r":
        argv = argv[1:]

    def copy_path(value):
        if value.startswith("mock-worker:"):
            return remote_path(value.removeprefix("mock-worker:"))
        return Path(value)

    if scenario == "stage-failure" and any("space name" in value for value in argv):
        return 1
    if scenario == "interrupted" and any("space name" in value for value in argv):
        os.kill(os.getppid(), signal.SIGTERM)
        return 1
    if scenario == "collect-failure" and argv[0].endswith("/time.out"):
        return 1
    if scenario == "output-failure" and argv[0].startswith("mock-worker:") and argv[0].endswith("/ex1.out"):
        return 1
    destination = copy_path(argv[-1])
    for value in argv[:-1]:
        source = copy_path(value)
        target = destination / source.name if destination.is_dir() else destination
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copy2(source, target)
    return 0


def cancel_recipe_group():
    group = os.getpgrp()
    assert group != int(os.environ["MOCK_DRIVER_GROUP"]), "The saved recipe must have its own process group"
    os.killpg(group, signal.SIGTERM)


def fixture(root, scenario):
    root.mkdir()
    for folder in ("tools with spaces", "worker", "local results", "dtm site/bin"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    tools = root / "tools with spaces"
    for name in ("ssh", "scp", "remsh", "rcp", "getlock", "releaselock"):
        path = tools / name if name in {"ssh", "scp", "remsh", "rcp"} else root / "dtm site/bin" / name
        executable(path, f'exec {shlex.quote(sys.executable)} -B {shlex.quote(__file__)} --mock {name} "$@"\n')
    local = root / "local results"
    env = {
        "PATH": str(tools) + os.pathsep + os.defpath,
        "LC_ALL": "C",
        "MOCK_ROOT": str(root),
        "MOCK_SCENARIO": scenario,
        "MOCK_DRIVER_GROUP": str(os.getpgrp()),
        "CTI_SSH": str(tools / "ssh"),
        "CTI_HOME": str(ROOT),
        "CTI_GROUPS": str(root / "groups with spaces"),
        "DTM_HOME_DIR": str(root / "dtm site"),
        "CTI_TARGET_OS": "Linux",
        "REAL_HARDWARE_INPUT": "ref",
        "REAL_HARDWARE_MACHINE": "mock-worker",
        "REAL_HARDWARE_LOCK_MACHINE": "mock-clock",
        "REAL_HARDWARE_TIME_LIMIT": "1",
        "REAL_HARDWARE_REMOTE_SHELL": str(tools / "ssh"),
        "REAL_HARDWARE_COPY": str(tools / "scp"),
        "TIME_LIMIT": "8",
        "PERF_NUM_COPIES": "2",
        "PERF_BIND_PROC": "TRUE",
        "PERF_BIND_CMDS": r'BIND0=\"env BOUND=0\" BIND1=\"env BOUND=1\"',
        "LD_LIBRARY_PATH": "/directory with spaces/it's lib",
        "REMOTE_ENV": "FIXTURE_AMOUNT=two^FIXTURE_LABEL='two words'",
    }
    return local, env


def verify_wrapper(root):
    local, env = fixture(root, "wrapper")
    program = local / "quoted 'program"
    executable(program, 'for arg do printf "%s\\000" "$arg"; done\nexit 7\n')
    args = ["two words", "", "a 'quote'", "*", "two\nlines\n", '$(printf changed)', "x;y"]
    alias = root / "site SSH wrapper"
    alias.symlink_to(RSH)
    for launcher, environment in (([RSH], env), ([sys.executable, RSH], {**env, "CTI_SSH": ""}), ([alias], env)):
        result = run([*launcher, "mock-worker", program, *args], local, environment)
        assert (result.returncode, result.stdout, result.stderr) == (7, "\0".join([*args, ""]), ""), result
        for invalid in (["-invalid", program], ["mock-worker"], ["mock worker", program], ["mock-worker", ""]):
            result = run([*launcher, *invalid], local, environment)
            assert result.returncode == 2, result
    missing = run([RSH, "mock-worker", program], local, {**env, "CTI_SSH": str(root / "missing ssh")})
    assert missing.returncode == 127, missing
    client = Path(env["CTI_SSH"]).with_name("text client")
    client.write_text(f'exec {shlex.quote(env["CTI_SSH"])} "$@"\n')
    client.chmod(0o755)
    fallback = root / "fallback clients"
    fallback.mkdir()
    executable(fallback / client.name, "exit 99\n")
    search = os.pathsep.join((str(client.parent), str(fallback), env["PATH"]))
    for launcher in ([RSH], [alias]):
        for configured in (str(client), client.name):
            result = run([*launcher, "mock-worker", program, *args], local,
                         {**env, "PATH": search, "CTI_SSH": configured})
            assert (result.returncode, result.stdout, result.stderr) == (7, "\0".join([*args, ""]), ""), result
    assert len((root / "events.jsonl").read_text().splitlines()) == 7


def verify_recipe(root, scenario, expected_status, expected_workspaces):
    local, env = fixture(root, scenario)
    groups = Path(env["CTI_GROUPS"]) / "Perf/bin/run_utils"
    groups.mkdir(parents=True)
    for tool in TOOLS.glob("*_Perf_perf_ref"):
        shutil.copy2(tool, groups)
    for folder in ("data/ref/input", "data/ref/output", "data/all/input", "input.ref", "output.ref"):
        (local / folder).mkdir(parents=True, exist_ok=True)
    (local / "data/ref/input/ex1.in").write_text("fixture benchmark\n")
    (local / "data/ref/output/ex1.out").write_text(
        "different baseline\n" if scenario == "mismatch" else "fixture benchmark\n")
    (local / "data/all/input/space name").write_text("space input")
    (local / "input.ref/extra").write_text("application input")
    (local / "output.ref/expected").write_text("application reference")
    executable(local / "rscript.sh", "exit 0\n")
    executable(local / "ex1.runvanilla.sh", 'printf "%s\\n" "$@" >> vanilla.log\n')
    executable(local / "ex1", """\
[ "$(cat 'space name')" = "space input" ] && [ "$(cat extra)" = "application input" ] &&
  [ "$(cat expected)" = "application reference" ] && [ -f rscript.sh ] || exit 40
[ "$FIXTURE_AMOUNT:$FIXTURE_LABEL" = "two:two words" ] || exit 41
[ "$LD_LIBRARY_PATH" = "/directory with spaces/it's lib" ] || exit 42
[ "${PWD##*/}" = "run$BOUND" ] || exit 43
case "$MOCK_SCENARIO:$BOUND" in
    runtime-failure:0) exit 9 ;;
    core:0) printf 'fixture core dumped\\n' >> ../time.out; exit 9 ;;
    sigabrt:0)
        printf 'fixture output before abort\\n'
        printf 'fixture diagnostic before abort\\n' >&2
        printf 'synthetic crash artifact\\n' > core.fixture
        ulimit -c 0
        kill -ABRT "$$"
        ;;
esac
cat
""")
    if scenario == "unlocked":
        env["REAL_HARDWARE_DISABLE_LOCKING"] = "TRUE"
        del env["REAL_HARDWARE_LOCK_MACHINE"]
        del env["DTM_HOME_DIR"]
    if scenario in {"hpux", "hpux-legacy"}:
        env.update(CTI_TARGET_OS="HP-UX", REAL_HARDWARE_REMOTE_SHELL=str(Path(env["CTI_SSH"]).with_name("remsh")),
                   REAL_HARDWARE_COPY=str(Path(env["REAL_HARDWARE_COPY"]).with_name("rcp")))
        if scenario == "hpux-legacy":
            executable(Path(env["CTI_SSH"]).with_name("python3"),
                       'printf "legacy fallback\n" > "$MOCK_ROOT/python-probe"\nexit 1\n')
    if scenario == "keep":
        env["REAL_HARDWARE_REMOVE_WORK_DIR"] = "FALSE"
    if scenario == "success":
        env["REAL_HARDWARE_VERIFY_TESTANDTRAIN"] = "TRUE"
        env["REAL_HARDWARE_MACHINE"] = "mock-spare,mock-worker"
        (local / "input.gz.ref").mkdir()
        (local / "output.gz.ref").mkdir()
        (local / "input.gz.ref/ex.input.gz").write_bytes(gzip.compress(b"compressed input"))
        (local / "output.gz.ref/ex.out.ref.gz").write_bytes(gzip.compress(b"compressed output"))
    hook = local / "saved recipe 'one"
    generated = run([GENERATOR, "Perf/ex1", hook], local, env)
    assert generated.returncode == 0 and hook.is_file(), generated
    # Prove the saved hook can execute independently after generation.
    result = run([hook], local, env, start_new_session=True)
    log = (local / "real_hardware.out").read_text()
    compare = (local / "compare.results").read_text()
    assert result.returncode == expected_status, (scenario, result, log, compare)
    events = [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]
    kinds = [event[0] for event in events]
    assert kinds.count("getlock") == (scenario != "unlocked"), events
    assert kinds.count("releaselock") == (scenario not in {"unlocked", "denied", "cancel-denial"}), events
    assert (root / "active-lock").exists() == (scenario == "release-failure")
    if scenario not in {"unlocked", "denied", "cancel-denial"}:
        assert kinds[-1] == "releaselock", events
    if scenario in {"denied", "cancel-denial"}:
        assert kinds == ["getlock"], events
    if scenario == "cancel-grant":
        assert kinds == ["getlock", "releaselock"], events
    if scenario in {"collision", "denied"}:
        assert not any(event[0] in {"rcp", "scp"} or "/bin/rm" in event for event in events), events
    remaining = list((root / "worker").iterdir())
    assert len(remaining) == expected_workspaces, (scenario, remaining, log)
    if scenario == "collision":
        assert (remaining[0] / "foreign-evidence").read_text() == "untouched"
    else:
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o700 for path in remaining)
    if scenario in {"success", "unlocked", "hpux", "hpux-legacy", "mismatch", "keep"}:
        for slot in (0, 1):
            assert (local / f"run{slot}/ex1.out").read_text() == "fixture benchmark\n", log
            assert (local / f"run{slot}/ex1.err").read_text() == "", log
    if scenario == "hpux-legacy":
        assert (root / "python-probe").is_file()
    if scenario == "success":
        assert (local / "vanilla.log").read_text() == "SPECIN=test\nSPECOUT=test\nSPECIN=train\nSPECOUT=train\n"
        assert "fixture clock" in (local / "time.out").read_text()
        assert all(tag in (local / "time.out").read_text() for tag in ("real ", "user ", "sys "))
        assert any("ex.input" in element for event in events for element in event), events
        assert any("ex.out.ref" in element for event in events for element in event), events
    if scenario in {"runtime-failure", "core"}:
        assert "Worker benchmark exited with status 9" in compare and (local / "time.out").is_file(), log
    if scenario == "sigabrt":
        assert f"Worker benchmark exited with status {128 + signal.SIGABRT}" in compare, (log, compare)
        assert (remaining[0] / "run0/core.fixture").read_text() == "synthetic crash artifact\n", log
        saved = list(local.glob("failure-opencti-*/run0"))
        assert len(saved) == 1 and (local / "time.out").is_file(), log
        assert (saved[0] / "ex1.out").read_text() == "fixture output before abort\n", log
        assert (saved[0] / "ex1.err").read_text() == "fixture diagnostic before abort\n", log
        assert (saved[0].parent / "run1/ex1.out").read_text() == "fixture benchmark\n", log
    if scenario == "mismatch":
        assert "different baseline" in compare and "fixture benchmark" in compare, compare
    elif expected_status == 0:
        assert compare == "", compare
    else:
        assert compare, log


def main():
    cases = {
        "success": (0, 0),
        "mismatch": (0, 0),
        "unlocked": (0, 0),
        "hpux": (0, 0),
        "hpux-legacy": (0, 0),
        "keep": (0, 1),
        "denied": (1, 0),
        "cancel-grant": (143, 0),
        "cancel-denial": (143, 0),
        "collision": (1, 1),
        "stage-failure": (1, 0),
        "interrupted": (143, 0),
        "runtime-failure": (1, 1),
        "core": (1, 1),
        "sigabrt": (1, 1),
        "collect-failure": (1, 1),
        "output-failure": (1, 1),
        "cleanup-failure": (1, 1),
        "release-failure": (1, 0),
    }
    with TemporaryDirectory(prefix="opencti-mock-worker-", dir="/tmp") as directory:
        root = Path(directory)
        verify_wrapper(root / "wrapper")
        for name, (status, remaining) in cases.items():
            verify_recipe(root / name, name, status, remaining)
    print(json.dumps({"platform": f"{os.uname().sysname}/{os.uname().machine}",
                      "ssh_argument_round_trip": True, "python_and_symlink_entry_points_match": True,
                      "executable_text_ssh_client_preserved": True,
                      "scenarios": list(cases)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(mock(sys.argv[2], sys.argv[3:]) if sys.argv[1:2] == ["--mock"] else main())
