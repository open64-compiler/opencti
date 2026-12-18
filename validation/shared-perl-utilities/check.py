"""Run archived-versus-Python shared utility checks in disposable ARM64 copies."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "validation/classic-shell-audit"))

from cti.classic_failures import page_data, read_filters, validate_snapshot
from cti.classic_refresh import diagnostic
from lib.classic_exports import export, update_cache
from lib.classic_data import read_cache
from result_reporting import seed


def command(argv, work, env=None, status=None):
    result = subprocess.run(argv, cwd=work, env=env, capture_output=True, timeout=20)
    if status is not None:
        assert result.returncode == status, (argv, result)
    return result


def tree(path):
    return {str(p.relative_to(path)): (stat.S_IMODE(p.lstat().st_mode),
             os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
            for p in sorted(path.rglob("*"))}


def stage(root, oracle):
    outside = root / "outside"
    outside.mkdir(parents=True)
    (outside / "original").write_bytes(b"original evidence")
    snapshots = []
    for label, argv in (("old", ["perl", oracle / "Scripts/utils/stageCompareWorkspace.pl"]),
                        ("python", [ROOT / "Scripts/utils/stageCompareWorkspace.py"])):
        source = root / label
        (source / "support").mkdir(parents=True)
        (source / "support/tool").write_bytes(b"support")
        (source / "support/tool").chmod(0o755)
        (source / "file-link").symlink_to(outside / "original")
        (source / "outside-dir").symlink_to(outside, target_is_directory=True)
        (source / "internal-dir").symlink_to("support", target_is_directory=True)
        (source / "support/loop").symlink_to("..", target_is_directory=True)
        replay = source / ".cti-compare.replay"
        replay.mkdir()
        (replay / "retained").write_text("older replay")
        before = tree(source)
        destination = replay / "workspace"
        command([*argv, source, destination], root, status=0)
        snapshots.append(tree(destination))
        assert (destination / "file-link").read_bytes() == b"original evidence"
        (destination / "file-link").write_text("private mutation")
        assert (outside / "original").read_bytes() == b"original evidence"
        assert all((source / name).is_symlink() if isinstance(data[1], str) else
                   (source / name).read_bytes() == data[1] if isinstance(data[1], bytes) else
                   (source / name).is_dir() for name, data in before.items())
    assert snapshots[0] == snapshots[1]


def reporting(root, oracle):
    original = root / "original"
    messages = seed(original, [("One", ["One/pass", "One/missing"]), ("Two", ["Two/cancelled"])])
    (messages / "result.1").write_text("One/pass SuccessExec\n")
    (messages / "unit_finished.1").touch()
    (messages / "dtm_cancel.2").touch()
    (messages / "run.1.Post").write_text("saved post hook\n")
    (original / "log.errmsg").write_text("saved diagnostics\n")
    (original / "recorded.log").write_bytes(b"protect original")
    before = tree(original)
    observations = []
    for label, argv in (("old", ["perl", oracle / "bin/genTestLog"]), ("python", [ROOT / "bin/genTestLog"])):
        copy = root / label
        shutil.copytree(original, copy)
        command([*argv, "-w", copy], root, status=0)
        log = (copy / "log").read_text()
        assert "PASS=1,  FAIL=2,  RUNNING=0" in log and "One/missing" in log
        observations.append(re.sub(r"(?m)^# (?:TIME_TAKEN -->|End Time was).*$", "# volatile time", log))
    assert observations[0] == observations[1]
    assert tree(original) == before


def limiters(root, oracle):
    root.mkdir()
    old = ["perl", oracle / "Scripts/limit.pl"]
    new = [ROOT / "Scripts/limit.py"]
    def status(result):
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    for args, expected in (
        (["-q", "/bin/sh", "-c", "exit 23"], 23),
        (["-e7", "/bin/sh", "-c", "exit 7"], 7),
        (["-q", "/bin/sh", "-c", 'printf "%s\n" "$1"', "sh", "space '$*"], 0),
        (["-q", "/nonexistent/cti-command"], 1),
        (["-q", "-s1", "/bin/sleep", "10"], 142),
        (["-q", "-P", "-s1", "-Z15", "/bin/sleep", "10"], 143),
        (["-q", "/bin/sh", "-c", "ulimit -c 0; kill -ABRT $$"], 134),
    ):
        left = command([*old, *args], root)
        right = command([*new, *args], root)
        assert status(left) == status(right) == expected, (args, left, right)
        assert left.stdout == right.stdout
    sizes = []
    for label, argv in (("old-limit", old), ("python-limit", new)):
        work = root / label
        work.mkdir()
        writer = "import signal;signal.signal(signal.SIGXFSZ,signal.SIG_IGN);open('file','wb',buffering=0).write(b'x'*65536)"
        result = command([*argv, "-q", "-f4", sys.executable, "-c", writer], work)
        sizes.append((status(result), (work / "file").stat().st_size))
    assert sizes[0] == sizes[1] and 0 < sizes[0][1] <= 4096
    for label, argv in (("old", ["perl", oracle / "Scripts/real_hardware_scripts/dan_limit.pl"]),
                        ("python", [ROOT / "Scripts/real_hardware_scripts/dan_limit.py"])):
        work = root / label
        work.mkdir()
        result = command([*argv, "2", "/bin/sh", "-c", "exit 7"], work, status=7)
        assert (work / "tmpfile").read_bytes() == b"Exit Status = 1792\n\n"
        timed = command([*argv, "1", "/bin/sleep", "10"], work)
        assert status(timed) == 143 and b"Timelimit exceeded" in timed.stdout
    parent = subprocess.Popen([sys.executable, "-c",
        "import subprocess,time; p=subprocess.Popen(['/bin/sleep','30']);print(p.pid,flush=True);p.wait()"],
        stdout=subprocess.PIPE, text=True, start_new_session=True)
    try:
        child = int(parent.stdout.readline())
        results = []
        for argv in (["perl", oracle / "Scripts/killtree.pl"], [ROOT / "Scripts/killtree.py"]):
            result = command([*argv, "-n", "15", str(parent.pid)], root, status=0)
            line = next(line for line in result.stderr.decode().splitlines() if "kill 15 " in line)
            victims = set(map(int, line.partition("kill 15 ")[2].split()))
            results.append(victims)
        assert results[0] == results[1] == {parent.pid, child}
        for argv in (["perl", oracle / "Scripts/killtree.pl"], [ROOT / "Scripts/killtree.py"]):
            result = command([*argv, "-n", "-g", "15", str(parent.pid)], root, status=0)
            line = next(line for line in result.stderr.decode().splitlines() if "kill -15 " in line)
            assert set(map(int, line.partition("kill -15 ")[2].split())) == {parent.pid}
        command([ROOT / "Scripts/killtree.py", "15", str(parent.pid)], root, status=0)
        assert parent.wait(timeout=5) == -signal.SIGTERM
    finally:
        try:
            os.killpg(parent.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        parent.wait()


def build(root, oracle):
    root.mkdir()
    # Run the actual Linux make wrapper with a path and assignment containing spaces.
    for label, argv in (("old", ["perl", oracle / "bin/gmake"]), ("python", [ROOT / "bin/gmake"])):
        work = root / label
        work.mkdir()
        (work / "Makefile").write_text('all:\n\t@printf "%s\\n" "$(VALUE)" > result\n')
        command([*argv, "-f", work / "Makefile", "VALUE=space and 'quote'"], work,
                env={**os.environ, "CTI_HOME": str(oracle)}, status=0)
        assert (work / "result").read_bytes() == b"space and 'quote'\n"
    outputs = []
    for label, argv in (("old", ["perl", oracle / "Scripts/utils/buildAuxiliaryModules.pl"]),
                        ("python", [ROOT / "Scripts/utils/buildAuxiliaryModules.py"])):
        work = root / ("aux-" + label)
        source = work / "groups/Fixture/Src/support"
        source.mkdir(parents=True)
        (source / "test.c").write_text("int auxiliary(void) {return 7;}\n")
        destination = work / "workspace"
        destination.mkdir()
        env = {**os.environ, "CTI_HOME": str(oracle), "CTI_GROUPS": str(work / "groups"), "EXT_TO_FE": "c:CC",
               "CC": "/usr/bin/gcc", "CC_OPTIONS": "-Wall", "TEST_AUXMODDIR": "support",
               "TEST_AUXMODFILES": "test.c", "DATA_MODE_FLAG": "", "CTI_OPT_SIGN": "-", "OPT_LEVEL": "0"}
        command([*argv, "Fixture", destination, ""], work, env, status=0)
        obj = destination / "support/test.o"
        outputs.append((obj.read_bytes(), (destination / "support/test.err").read_bytes()))
        (source / "test.c").write_text("#error new diagnostic\n")
        assert obj.read_bytes() == outputs[-1][0]
    assert outputs[0] == outputs[1]


def numeric_schedule(root, oracle):
    root.mkdir()
    schedule = root / "levels.sched"
    schedule.write_text('''for my $opt (0, 1) {
    new TestInfo DAYS=>[qw(fri)], OPTIONS=>"/tmp/O$opt.opt",
        ACTIONS=>"-x OPT_LEVEL=$opt clean run", WORKDIR=>"/tmp/work.DAY.O$opt",
        LOGNAME=>"/tmp/log.DAY.O$opt";
}
1;
''')
    env = {**os.environ, "CTI_HOME": str(oracle)}
    args = ["--operator-schedule", schedule]
    old = command(["perl", oracle / "tools/export-classic-schedule", *args], root, env, 0)
    env["CTI_PERL"] = "/nonexistent/cti-perl"
    current = command([ROOT / "tools/export-classic-schedule", *args], root, env, 0)
    assert json.loads(old.stdout) == json.loads(current.stdout), current.stdout
    dry_run = command([ROOT / "bin/tm-schedule.py", "-s", schedule, "-day", "fri",
                       "-run", "-dryrun"], root, env, 0).stdout.decode()
    for level in (0, 1):
        assert (f"-w /tmp/work.fri.O{level} -l /tmp/log.fri.O{level} "
                f"-f /tmp/O{level}.opt -x OPT_LEVEL={level} test_setting") in dry_run, dry_run


def linked_diagnostics(root, oracle):
    work = root / "work.fri"
    case = work / "Regression/Case"
    case.mkdir(parents=True)
    payload = work / "saved diagnostic"
    message = "bad.c:1: error: new failure"
    payload.write_text(message + "\n")
    link = case / "bad.err"
    link.symlink_to("../../saved diagnostic")
    before = tree(work)
    log = root / "log.fri"
    log.write_text(f"# TEST_WORK_DIR --> {work}\n# END OF HEADER\n# TOTAL TESTS=1,  PASS=0,  FAIL=1\n"
                   "# Total Number of COMPILATION FAILURES = 1\nRegression/Case/bad.c\n")
    schedule = root / "linked.sched"
    cache = root / "cache"
    schedule.write_text(f'$SCHED_Cache_dir="{cache}";\n$SCHED_filterout_KF=1;\n$SCHED_known_failures=1;\n'
                        f'new TestInfo DAYS=>[qw(fri)], OPTIONS=>"{root}/test.opt", '
                        f'WORKDIR=>"{root}/work.DAY", LOGNAME=>"{root}/log.DAY";\n1;\n')
    args = ["-sched", schedule, "-day", "fri", "-forceit"]
    env = {**os.environ, "CTI_HOME": str(oracle)}
    command(["perl", oracle / "bin/www/update_cache.pl", *args], root, env, 0)
    (cache / "errors.known_failures.cache").write_text(
        "$Cache_data = {'" + str(log) + "' => {'Regression/Case/bad.c' => "
        "{'ERR_TYPE'=>'COMPILATION FAILURES','ERR_MSG'=>'bad.c:1: error: old failure'}}};\n")
    old = command(["perl", oracle / "tools/export-classic-schedule", "--editable-failures", schedule],
                  root, env, 0)
    env["CTI_PERL"] = "/nonexistent/cti-perl"
    command([ROOT / "bin/www/update_cache.py", "--replace", *args], root, env, 0)
    current = json.loads(command([ROOT / "tools/export-classic-schedule", "--editable-failures", schedule],
                                 root, env, 0).stdout)
    assert current == json.loads(old.stdout), current["buckets"][0]["cells"]["fri"]
    definition = export("", schedule, ROOT)
    validate_snapshot(current, definition)
    page = page_data("linked", definition, current, read_filters("old_log=1", {}), None, {}, time.time())
    cell, = [item for item in page["rows"][0]["cells"] if item]
    failure, = cell["failures"]
    assert failure["message"] == message and not failure["known"] and cell["visible_total"] == 1
    assert tree(work) == before

    # Web reads still reject links, including valid local targets.
    params = (work, "Regression/Case/bad.c", "COMPILATION FAILURES", (work,))
    assert diagnostic(*params) == ""
    outside = root / "outside"
    outside.write_text("bad.c:1: error: outside\n")
    (work / "escape").symlink_to(outside)
    os.mkfifo(work / "fifo")
    for target in (outside, "../../escape", "bad.err", "missing", "../../fifo"):
        link.unlink()
        link.symlink_to(target)
        assert diagnostic(*params, stream=True) == "", target
    assert outside.read_text() == "bad.c:1: error: outside\n"


def schedule_and_cache(root, oracle):
    root.mkdir()
    env = {**os.environ, "CTI_HOME": str(oracle), "TZ": "UTC"}
    # Check both bundled for-loop schedules and every exporter mode on
    # a relocated, declarative schedule/cache with retained diagnostic bytes.
    for name in ("cti_regression/cti_regression.sched", "cti_perf/perf.sched"):
        source = ROOT / name
        for mode in ("", "--operator-schedule"):
            args = [mode] if mode else []
            old = json.loads(command(["perl", oracle / "tools/export-classic-schedule", *args, source], root, env, 0).stdout)
            current = json.loads(command([ROOT / "tools/export-classic-schedule", *args, source], root,
                                {**env, "CTI_PERL": "/nonexistent/cti-perl"}, 0).stdout)
            assert old == current, (name, mode)
    cache = root / "cache"
    cache.mkdir()
    work = root / "work.fri"
    case = work / "Regression/Case"
    case.mkdir(parents=True)
    (case / "bad.err").write_bytes(b"bad.c:1: error: fixture diagnostic\n")
    # The local operator bridge must still find an early diagnostic in a log
    # beyond the dashboard's bounded web-artifact view.
    with (case / "bad.err").open("ab") as large:
        large.truncate(9 * 1024 * 1024)
    (case / "mismatch.out.diff").write_bytes(b"1c1\n< actual\n---\n> reference\n")
    log = root / "log.fri"
    log.write_text(f"# TEST_WORK_DIR --> {work}\n# END OF HEADER\n# TOTAL TESTS=3,  PASS=1,  FAIL=2\n"
                   "# Total Number of COMPILATION FAILURES = 1\nRegression/Case/bad.c\n"
                   "# Total Number of OUTPUT DIFFERENCE FAILURES = 1\nRegression/Case/mismatch.c\n")
    (work / "rerun.saved.log").write_text("rerun capture")
    schedule = root / "site.sched"
    schedule.write_text(f'$SCHED_Title="P1 fixture";\n$SCHED_Cache_dir="{cache}";\n'
                        f'$SCHED_Menu{{"Help"}}="https://example.test/";\n'
                        f'new TestInfo OPTIONS=>"{root}/test.opt", VIEW=>"site", DAYS=>[qw(fri)], '
                        f'WORKDIR=>"{root}/work.DAY", LOGNAME=>"{root}/log.DAY", KEYWORDS=>"a,b";\n1;\n')
    # Pick a Friday close to the current log age and force the timestamp policy
    # for both independently invoked refresh implementations.
    env["TZ"] = "UTC"
    previous_clock = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        frozen = int(time.time())
        fixture_clock = root / "FixtureClock.pm"
        fixture_clock.write_text('package FixtureClock; BEGIN { *CORE::GLOBAL::time = sub () { 0 + $ENV{FIXTURE_EPOCH} }; '
                                 '*CORE::GLOBAL::localtime = sub (;$) { CORE::localtime(@_ ? $_[0] : $ENV{FIXTURE_EPOCH}) }; } 1;')
        command(["perl", "-I" + str(root), "-MFixtureClock", oracle / "bin/www/update_cache.pl",
                 "-sched", schedule, "-day", "fri", "-forceit"], root,
                {**env, "FIXTURE_EPOCH": str(frozen)}, 0)
        saved_cache = cache / "errors.fri.cache"
        baseline = read_cache(saved_cache)
        old_bytes = saved_cache.read_bytes()
        env_old = os.environ.get("CTI_HOME")
        os.environ["CTI_HOME"] = str(oracle)
        try:
            update_cache(schedule, ROOT, day="fri", force=True, epoch=frozen, replace=True)
        finally:
            if env_old is None:
                os.environ.pop("CTI_HOME", None)
            else:
                os.environ["CTI_HOME"] = env_old
        assert read_cache(saved_cache) == baseline, (baseline, read_cache(saved_cache))
        assert any(p.read_bytes() == old_bytes for p in cache.glob("errors.fri.cache.*"))
        known = cache / "errors.known_failures.cache"
        known.write_text("$Cache_data = {'" + str(log) + "' => {'Regression/Case/bad.c' => "
                         "{'ERR_TYPE'=>'COMPILATION FAILURES','ERR_MSG'=>'bad.c:1: error: fixture diagnostic'}}};\n")
        for mode in ("", "--operator-schedule", "--failures", "--editable-failures"):
            args = [mode] if mode else []
            old = json.loads(command(["perl", oracle / "tools/export-classic-schedule", *args, schedule], root, env, 0).stdout)
            new = command([ROOT / "tools/export-classic-schedule", *args, schedule], root,
                          {**env, "CTI_PERL": "/nonexistent/cti-perl"}, 0)
            assert old == json.loads(new.stdout), (mode, old, new.stdout)
            assert b"compatibility reader" not in new.stderr
        # A dynamic executable input deliberately retains the trusted legacy lane.
        dyn = root / "dynamic.sched"
        dyn.write_text(schedule.read_text().replace('$SCHED_Title="P1 fixture";', '$SCHED_Title=join(" ", "Dynamic", "fixture");'))
        old = json.loads(command(["perl", oracle / "tools/export-classic-schedule", dyn], root, env, 0).stdout)
        current = command([ROOT / "tools/export-classic-schedule", dyn], root, env, 0)
        assert json.loads(current.stdout) == old and b"trusted executable Perl" in current.stderr
    finally:
        if previous_clock is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous_clock
        time.tzset()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="cti-shared-utilities-") as folder:
        root = Path(folder)
        checks = (stage, reporting, limiters, build, schedule_and_cache, numeric_schedule, linked_diagnostics)
        for check in checks:
            check(root / check.__name__, args.oracle)
            print(f"Passed {check.__name__}", flush=True)
    print(json.dumps({"platform": f"{os.uname().sysname}/{os.uname().machine}",
                      "archived_perl_parity": [check.__name__ for check in checks],
                      "original_replay_evidence_preserved": True}, indent=2))


if __name__ == "__main__":
    main()
