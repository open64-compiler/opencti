"""Check actual Classic hook entry points against disposable unit workspaces."""

import argparse
import gzip
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "Scripts/utils"
FLOW = "cleanupFlowCollectHook.py"
OBJECTS = "removeDotOsHook.py"
GZIP = "gzipSomeFiles.py"


def tree(folder):
    return {
        str(path.relative_to(folder)): (
            stat.S_IMODE(path.lstat().st_mode),
            os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None,
        )
        for path in sorted(folder.rglob("*"))
    }


def files(folder, entries):
    for name, content in entries.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return folder


def fixture(base, result=b"SuccessExec\n", messages=b"Perf/case SuccessExec\n"):
    run_root = base / "campaign work"
    unit = run_root / "Perf/case"
    files(unit, {"all.s": b"assembly\n", "all.list": b"listing\n", "comp.err": b"compiler diagnostics\n",
                 "run/flow.data": b"profile\n", "run/flow.data.log": b"profile diagnostics\n",
                 "run/00000001/reference.out": b"first reference\n", "run/00000002/junk": b"scratch\n",
                 "run/00000002/module.mod": b"module bytes\n", "run/compiler output.o": b"object\n",
                 "run/core": b"crash evidence\n", "run/00000003/core.77": b"nested crash\n",
                 "unit.env": b"saved test environment\n", "source.c": b"source evidence\n",
                 "case.run.sh": b"saved replay command\n"})
    if result is not None:
        files(unit, {"case.result": result})
    msgdir = files(run_root / "TMmsgs", {"run.1.Post": b"existing hook output\n"})
    if messages is not None:
        files(msgdir, {"result.1": messages})
    env = {**os.environ, "TEST_WORK_DIR": str(run_root), "CTI_MSGS_FILE": str(msgdir / "result.1"),
           "REAL_HARDWARE_REMOVE_DOTOS": "TRUE", "CLEAN": "FALSE", "CTI_SAVE_MODS": "false"}
    env.pop("SAVED_TEST_WORK_DIR", None)
    unit.joinpath("run/00000002").chmod(0o700)
    return unit, env


def invoke(hook, unit, env, *, code=0, name="Perf/case"):
    output = Path(env["CTI_MSGS_FILE"]).with_name("run.1.Post")
    result = subprocess.run([HOOKS / hook, name, unit, output], env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == code, (hook, result)
    assert output.read_bytes() == b"existing hook output\n"


def failed_or_unknown(base):
    cases = {
        "failed": (b"ExecErr\n", b"Perf/case ExecErr\n"),
        "mixed": (b"SuccessExec\n", b"Perf/case/a SuccessExec\nPerf/case/b DiffPgmOut\n"),
        "missing": (None, None),
        "malformed": (b"SuccessExec\n" + b"\n" * 130 + b"CompileErr\n", b"Perf/case SuccessExec\n"),
        "canceled": (b"SuccessExec\n", b"UNIT Perf/case Cancelled\n"),
        "wrong-unit": (b"SuccessExec\n", b"Perf/other SuccessExec\n"),
        "partial": (None, b"Perf/case/a SuccessExec\n"),
    }
    for name, (marker, messages) in cases.items():
        unit, env = fixture(base / name, marker, messages)
        if name == "partial":
            Path(env["CTI_MSGS_FILE"]).with_name("enumfile.1").write_bytes(b"Perf/case/a\nPerf/case/b\n")
        before = tree(unit)
        for hook in (FLOW, OBJECTS, GZIP):
            invoke(hook, unit, env)
            assert tree(unit) == before, (name, hook)
    unit, env = fixture(base / "linked-verdict", None, b"Perf/case SuccessExec\n")
    outside = files(base / "retained", {"verdict": b"SuccessExec\n"})
    (unit / "case.result").symlink_to(outside / "verdict")
    before = tree(unit)
    for hook in (FLOW, OBJECTS, GZIP):
        invoke(hook, unit, env)
    assert tree(unit) == before
    unit, env = fixture(base / "linked-messages")
    msgfile = Path(env["CTI_MSGS_FILE"])
    msgfile.unlink()
    msgfile.symlink_to(outside / "verdict")
    before = tree(unit)
    for hook in (FLOW, OBJECTS, GZIP):
        invoke(hook, unit, env)
    assert tree(unit) == before


def scheduler_cancellation(base):
    for separate in (False, True):
        unit, env = fixture(base / ("worker-scratch" if separate else "campaign"))
        local_messages = Path(env["CTI_MSGS_FILE"]).parent
        if separate:
            saved = base / "saved campaign"
            env["SAVED_TEST_WORK_DIR"] = str(saved)
            messages = saved / "TMmsgs"
        else:
            env["SAVED_TEST_WORK_DIR"] = env["TEST_WORK_DIR"]
            messages = local_messages
        files(messages, {"dtm_cancel.1": b"Perf/case\n", "enumfile.1": b"Perf/case\n"})
        before, saved_before = tree(unit), tree(messages)
        for hook in (FLOW, OBJECTS, GZIP):
            invoke(hook, unit, env)
            assert tree(unit) == before and tree(messages) == saved_before, (separate, hook)


def saved_enumeration(base):
    expected = b"Perf/case/passed.c\nPerf/case/failed.c\n"
    results = b"Perf/case/passed.c SuccessExec\n"
    for kind in ("saved-only", "local-subset", "no-enumeration"):
        unit, env = fixture(base / kind, None, results)
        files(unit, {"failed/failed.result": b"ExecErr\n", "failed/test.o": b"object for failure replay\n"})
        if kind != "no-enumeration":
            saved = base / kind / "saved campaign"
            env["SAVED_TEST_WORK_DIR"] = str(saved)
            files(saved / "TMmsgs", {"enumfile.1": expected})
        if kind == "local-subset":
            Path(env["CTI_MSGS_FILE"]).with_name("enumfile.1").write_bytes(b"Perf/case/passed.c\n")
        before = tree(unit)
        for hook in (FLOW, OBJECTS, GZIP):
            invoke(hook, unit, env)
            assert tree(unit) == before, (kind, hook)

    unit, env = fixture(base / "complete", None, results + b"Perf/case/failed.c SuccessExec\n")
    saved = base / "complete" / "saved campaign"
    env["SAVED_TEST_WORK_DIR"] = str(saved)
    files(saved / "TMmsgs", {"enumfile.1": expected, "dtm_cancel.2": b"Perf/another-case\n"})
    saved_before = tree(saved)
    invoke(OBJECTS, unit, env)
    invoke(GZIP, unit, env)
    invoke(FLOW, unit, env)
    assert not (unit / "run/compiler output.o").exists()
    assert gzip.decompress((unit / "all.s.gz").read_bytes()) == b"assembly\n"
    assert (unit / "run/00000001/flow.data").read_bytes() == b"profile\n"
    assert tree(saved) == saved_before


def flow(base):
    unit, env = fixture(base / "pass")
    run = unit / "run"
    outside = files(base / "retained", {"some.log": b"outside failure", "report": b"shared evidence"})
    (run / "shared-link").symlink_to(outside, target_is_directory=True)
    os.link(outside / "report", run / "00000003/crash-copy")
    before = tree(outside)
    invoke(FLOW, unit, env)
    assert (run / "00000001/flow.data").read_bytes() == b"profile\n"
    assert (run / "00000001/flow.data.log").read_bytes() == b"profile diagnostics\n"
    assert (run / "00000001/reference.out").read_bytes() == b"first reference\n"
    assert stat.S_IMODE((run / "00000001/flow.data").stat().st_mode) == 0o644
    assert not (run / "00000002").exists() and not (run / "flow.data").exists()
    assert (run / "shared-link").is_symlink() and tree(outside) == before
    assert (run / "core").read_bytes() == b"crash evidence\n"
    assert (run / "00000003/core.77").read_bytes() == b"nested crash\n"
    retained = tree(unit)
    invoke(FLOW, unit, env)
    assert tree(unit) == retained

    for kind in ("collision", "profile-link", "destination-link", "missing-profile", "run-link"):
        unit, env = fixture(base / kind)
        run = unit / "run"
        if kind == "collision":
            files(run, {"00000001/flow.data.log": b"older retained profile log\n"})
        elif kind == "profile-link":
            (run / "flow.data").unlink()
            (run / "flow.data").symlink_to(outside / "report")
        elif kind == "destination-link":
            (run / "00000001/reference.out").unlink()
            (run / "00000001").rmdir()
            (run / "00000001").symlink_to(outside, target_is_directory=True)
        elif kind == "missing-profile":
            (run / "flow.data").unlink()
            (run / "flow.data.log").unlink()
        else:
            run.rename(unit / "saved run")
            run.symlink_to(outside, target_is_directory=True)
        retained = tree(unit)
        invoke(FLOW, unit, env)
        assert tree(unit) == retained and tree(outside) == before, kind


def objects(base):
    outside = files(base / "retained", {"outside.o": b"object", "outside.mod": b"module", "notes/log": b"evidence"})
    for clean, save_mods, enabled, remove_o, remove_mod in (
        ("FALSE", "false", "TRUE", True, True),
        ("False", "true", "TRUE", True, False),
        ("TRUE", "false", "TRUE", False, False),
        ("FALSE", "false", "FALSE", False, False),
    ):
        unit, env = fixture(base / f"{clean}-{save_mods}-{enabled}")
        run = unit / "run"
        (run / "outside dir").symlink_to(outside, target_is_directory=True)
        (run / "linked.o").symlink_to(outside / "outside.o")
        os.link(outside / "outside.mod", run / "hardlink.mod")
        files(run, {"nested/odd\nname.o": b"object with unusual filename\n"})
        before = tree(outside)
        env.update(CLEAN=clean, CTI_SAVE_MODS=save_mods, REAL_HARDWARE_REMOVE_DOTOS=enabled)
        invoke(OBJECTS, unit, env)
        assert (run / "compiler output.o").exists() != remove_o
        assert (run / "nested/odd\nname.o").exists() != remove_o
        assert (run / "00000002/module.mod").exists() != remove_mod
        assert (run / "linked.o").is_symlink() and (run / "hardlink.mod").is_file()
        assert (run / "core").read_bytes() == b"crash evidence\n" and tree(outside) == before
        assert stat.S_IMODE((run / "00000002").stat().st_mode) == (0o770 if enabled == "TRUE" else 0o700)


def compression(base):
    unit, env = fixture(base / "pass", None, b"Perf/case/a SuccessExec\nPerf/case/b SuccessExec\n")
    Path(env["CTI_MSGS_FILE"]).with_name("enumfile.1").write_bytes(b"Perf/case/a\nPerf/case/b\n")
    source = unit / "all.s"
    source.chmod(0o640)
    os.utime(source, (1600000000, 1600000000))
    invoke(GZIP, unit, env)
    assert not source.exists() and not (unit / "all.list").exists()
    compressed = unit / "all.s.gz"
    assert gzip.decompress(compressed.read_bytes()) == b"assembly\n"
    assert gzip.decompress((unit / "all.list.gz").read_bytes()) == b"listing\n"
    assert stat.S_IMODE(compressed.stat().st_mode) == 0o640 and compressed.stat().st_mtime == 1600000000
    assert (unit / "comp.err").read_bytes() == b"compiler diagnostics\n"
    assert (unit / "run/core").read_bytes() == b"crash evidence\n"
    retained = tree(unit)
    invoke(GZIP, unit, env)
    assert tree(unit) == retained

    outside = files(base / "retained", {"all.s": b"retained source\n", "all.list": b"retained listing\n",
                                        "output.gz": b"existing evidence\n"})
    for kind in ("source-links", "output-collision"):
        unit, env = fixture(base / kind)
        if kind == "source-links":
            (unit / "all.s").unlink()
            (unit / "all.s").symlink_to(outside / "all.s")
            (unit / "all.list").unlink()
            os.link(outside / "all.list", unit / "all.list")
        else:
            files(unit, {"all.s.gz": b"previous archive\n"})
            (unit / "all.list.gz").symlink_to(outside / "output.gz")
        before, retained = tree(outside), tree(unit)
        invoke(GZIP, unit, env)
        assert tree(outside) == before and tree(unit) == retained

    unit, env = fixture(base / "manual")
    output = Path(env["CTI_MSGS_FILE"]).with_name("run.1.Post")
    result = subprocess.run([HOOKS / GZIP, "Perf/case", unit, output],
                            env={key: value for key, value in env.items() if key not in {"TEST_WORK_DIR", "CTI_MSGS_FILE"}},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and gzip.decompress((unit / "all.s.gz").read_bytes()) == b"assembly\n", result


def boundary(base):
    unit, env = fixture(base / "configured")
    other, _ = fixture(base / "outside")
    before = tree(other)
    for hook in (FLOW, OBJECTS, GZIP):
        invoke(hook, other, env, code=1)
        invoke(hook, unit, env, code=1, name="../case")
    unit.rename(unit.with_name("saved original"))
    unit.symlink_to(other, target_is_directory=True)
    for hook in (FLOW, OBJECTS, GZIP):
        invoke(hook, unit, env, code=1)
    assert tree(other) == before
    unit, env = fixture(base / "linked-group")
    unit.parent.rename(unit.parent.with_name("backup"))
    unit.parent.symlink_to(other.parent, target_is_directory=True)
    for hook in (FLOW, OBJECTS, GZIP):
        invoke(hook, unit, env, code=1)
    assert tree(other) == before


def nested_mount(base):
    unit, env = fixture(base)
    mounted = unit / "run/mounted evidence"
    assert mounted.is_dir(), mounted
    outside = files(mounted, {"keep.o": b"original object\n", "keep.log": b"original log\n"})
    before = tree(outside)
    for hook in (OBJECTS, FLOW):
        invoke(hook, unit, env)
        assert tree(outside) == before
    assert not (unit / "run/00000002").exists()
    return unit.stat().st_dev == mounted.stat().st_dev



def configured_post_run_hooks(base, home):
    from collection_scripts import run_driver, verdict
    from generated_hooks import REGRESSION, option, regression_setup
    from immediate_hooks import write_hook

    for separate in (False, True):
        for passing in (True, False):
            root = base / f"scratch-{separate}-pass-{passing}"
            unit = regression_setup(root, ("first",))
            if not passing:
                (unit / "Masters/first.out").write_text("different baseline\n")
            seed = write_hook(root, home, "seed-hook-files", """mkdir -p "$2/run/00000001" "$2/run/00000002"
printf 'profile\\n' > "$2/run/flow.data"
printf 'reference\\n' > "$2/run/00000001/reference.out"
printf 'scratch\\n' > "$2/run/00000002/stale"
printf 'core evidence\\n' > "$2/run/core"
printf 'assembly\\n' > "$2/all.s"
printf 'listing\\n' > "$2/all.list"
printf 'object\\n' > "$2/cleanup-probe.o"
printf 'module\\n' > "$2/cleanup-probe.mod"
""")
            (unit / "tmconfig").write_text(
                option("PRE_RUN_HOOKS", seed) + option("POST_RUN_HOOKS", OBJECTS, GZIP, FLOW)
            )
            work, log = run_driver(root, home, REGRESSION, "campaign", overrides={
                "DTM_USE_REAL_WORKDIR": "false" if separate else "true",
                "REAL_HARDWARE_REMOVE_DOTOS": "TRUE",
                "CTI_SAVE_MODS": "false",
                "CLEAN": "FALSE",
            })
            saved = work / REGRESSION
            assert verdict(work, REGRESSION, "first") == ("SuccessExec" if passing else "DiffPgmOut"), log
            assert (saved / "run/core").read_bytes() == b"core evidence\n"
            assert (saved / "run/00000001/reference.out").read_bytes() == b"reference\n"
            if passing:
                assert not (saved / "cleanup-probe.o").exists() and not (saved / "cleanup-probe.mod").exists()
                assert not (saved / "all.s").exists() and not (saved / "all.list").exists()
                assert gzip.decompress((saved / "all.s.gz").read_bytes()) == b"assembly\n"
                assert gzip.decompress((saved / "all.list.gz").read_bytes()) == b"listing\n"
                assert (saved / "run/00000001/flow.data").read_bytes() == b"profile\n"
                assert not (saved / "run/00000002").exists()
            else:
                for name, content in (("all.s", b"assembly\n"), ("all.list", b"listing\n"),
                                      ("cleanup-probe.o", b"object\n"), ("cleanup-probe.mod", b"module\n"),
                                      ("run/flow.data", b"profile\n"), ("run/00000002/stale", b"scratch\n")):
                    assert (saved / name).read_bytes() == content
                assert not list(saved.glob("all.*.gz"))
                assert (saved / "first.env").is_file() and (saved / "first.out").is_file()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mount-case", type=Path, help="fixture root with a writable bind at campaign work/Perf/case/run/mounted evidence")
    parser.add_argument("--classic-home", type=Path, help="configured Classic installation for the campaign checks")
    args = parser.parse_args()
    checks = (failed_or_unknown, scheduler_cancellation, saved_enumeration, flow, objects, compression, boundary)
    with TemporaryDirectory(prefix="opencti-workspace-hooks-", dir="/tmp") as work:
        for check in checks:
            check(Path(work) / check.__name__)
        if args.classic_home:
            configured_post_run_hooks(Path(work) / "configured", args.classic_home)
    observed = {"platform": f"{os.uname().sysname}/{os.uname().machine}",
                "checks": [check.__name__ for check in checks]}
    if args.classic_home:
        observed["configured_python_post_run_hooks"] = True
    if args.mount_case:
        observed["nested_writable_mount_same_device"] = nested_mount(args.mount_case)
        observed["nested_writable_mount_preserved"] = True
    print(json.dumps(observed, indent=2))


if __name__ == "__main__":
    main()
