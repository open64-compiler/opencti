"""Verify Classic's implicit auxiliary build and saved regression replay."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from campaign_scripts import run
from collection_scripts import FIXTURES, run_driver, verdict


UNIT = "Regression/Auxiliary"
SOURCES = {
    "alpha.c": '#ifndef AUX_FLAG\n#error missing campaign flag\n#endif\nint alpha(void) { return AUX_FLAG; }\n',
    "omega.c": 'int omega(void) { return 7; }\n',
}
CASE_SOURCE = (
    '#include <stdio.h>\nint alpha(void); int omega(void);\n'
    'int main(void) { printf("%d\\n", alpha() + omega()); return 0; }\n'
)


def prepare(root, auxdir, files=None, *, mode="success"):
    unit = root / "groups" / UNIT
    src = unit / "Src"
    src.mkdir(parents=True)
    (unit / "Masters").mkdir()
    (root / "home").mkdir()
    group_options = (FIXTURES / "groups/Regression/tmconfig").read_text()
    (unit.parent / "tmconfig").write_text(group_options.replace("FT01 FT02 FT03 FT03NoMaster", "Auxiliary"))
    options = [f'TEST_AUXMODDIR="{auxdir}"', "CC_OPTIONS=-DAUX_FLAG=5"]
    if files is not None:
        options.append(f'TEST_AUXMODFILES="{" ".join(files)}"')
    if mode == "success":
        options.append('LIBS="alpha.o omega.o"')
    (unit / "tmconfig").write_text("\n".join(options) + "\n")
    if mode != "missing":
        support = src / auxdir
        support.mkdir(parents=True)
        for name in SOURCES:
            content = SOURCES[name]
            if mode == "broken" and name == "alpha.c":
                content = "#error deliberate auxiliary failure\n"
            (support / name).write_text(content)
        if files is None and mode == "success":
            (support / "quoted file's.c").write_text("int unused_support(void) { return 9; }\n")
    for name in ("first", "second"):
        content, output = (CASE_SOURCE, "12\n") if mode == "success" else (
            '#include <stdio.h>\nint main(void) { puts("case ran"); return 0; }\n', "case ran\n")
        (src / f"{name}.c").write_text(content)
        (unit / "Masters" / f"{name}.out").write_text(output)

    trace = root / "compiler.jsonl"
    compiler = root / "recording-cc"
    compiler.write_text(f'''#!/usr/bin/python3
import json
import os
import sys
with open({str(trace)!r}, "a") as log:
    log.write(json.dumps([os.getcwd(), *sys.argv[1:]]) + "\\n")
os.execv("/usr/bin/gcc", ["gcc", *sys.argv[1:]])
''')
    compiler.chmod(0o755)
    return compiler, trace


def build_and_replay(root, home, auxdir, files, expected_order):
    compiler, trace = prepare(root, auxdir, files)
    saved, log = run_driver(
        root, home, UNIT, "saved", overrides={"CC": str(compiler), "DTM_USE_REAL_WORKDIR": "false"},
    )
    unit = saved / UNIT
    for case in ("first", "second"):
        assert verdict(saved, UNIT, case) == "SuccessExec", log

    invocations = [json.loads(line) for line in trace.read_text().splitlines()]
    support = [args for args in invocations if Path(args[0]).name == Path(auxdir).name]
    order = [next(Path(arg).name for arg in command[1:] if arg.endswith(".c")) for command in support]
    assert order == expected_order and all("-DAUX_FLAG=5" in command for command in support), support
    assert not Path(support[0][0]).exists(), "Classic should have removed its worker scratch directory"
    assert (unit / auxdir / "alpha.o").is_file()
    object_links = {name: unit / name for name in ("alpha.o", "omega.o")}
    for name, link in object_links.items():
        assert link.is_symlink() and link.resolve() == (unit / auxdir / name).resolve()
        assert not os.path.isabs(link.readlink())
    built = {name: path.read_bytes() for name, path in object_links.items()}

    reopened = root / "relocated saved attempt"
    shutil.copytree(unit, reopened, symlinks=True)
    for phase in ("compile", "link", "run", "compare-out"):
        script = f"./first.{phase}.sh"
        result = run([script], reopened)
        assert result.returncode == 0, (phase, result, (reopened / "first.err").read_text())
    assert (reopened / "first.out").read_bytes() == b"12\n"
    assert {name: (reopened / name).read_bytes() for name in built} == built
    assert {name: path.read_bytes() for name, path in object_links.items()} == built
    replay_invocations = [json.loads(line) for line in trace.read_text().splitlines()][len(invocations):]
    assert len(replay_invocations) == 2 and all(Path(args[0]) == reopened for args in replay_invocations)
    return order


def failed_preparation(root, home):
    outcomes = {}
    for mode in ("missing", "broken"):
        fixture = root / mode
        compiler, trace = prepare(fixture, "support", ["alpha.c"], mode=mode)
        # A missing directory without a file list previously slipped through this hook.
        if mode == "missing":
            opts = fixture / "groups" / UNIT / "tmconfig"
            opts.write_text('TEST_AUXMODDIR="support"\n')
        work, log = run_driver(
            fixture, home, UNIT, "saved", overrides={"CC": str(compiler), "DTM_USE_REAL_WORKDIR": "false"},
        )
        unit = work / UNIT
        assert "PRERUNHOOK ERRORS" in log, log
        assert f"UNIT {UNIT} PreRunHookError\n" == (work / "TMmsgs/result.1").read_text()
        assert not list(unit.glob("*.compile.sh")) and not list(unit.glob("*.out"))
        if mode == "missing":
            assert not trace.exists() and "Cannot read auxiliary source directory" in log, log
        else:
            assert "deliberate auxiliary failure" in (unit / "support/alpha.err").read_text()
            assert not (unit / "support/alpha.o").exists()
        outcomes[mode] = "PreRunHookError with no test phases started"
    return outcomes


def linked_destination(root, home):
    compiler, trace = prepare(root, "support", ["alpha.c"])
    worker = root / "worker"
    destination = worker / UNIT
    destination.mkdir(parents=True)
    retained = root / "retained evidence"
    retained.mkdir()
    previous = retained / "alpha.err"
    previous.write_text("older auxiliary diagnostics\n")
    (destination / "support").symlink_to(retained, target_is_directory=True)
    result = run(
        ["/usr/bin/perl", home / "Scripts/utils/buildAuxiliaryModules.pl", UNIT, destination, ""],
        root, {**os.environ, "CTI_HOME": str(home), "CTI_GROUPS": str(root / "groups"), "CC": str(compiler),
               "TEST_WORK_DIR": str(worker), "CTI_MSGS_FILE": str(root / "hook-result"),
               "TEST_AUXMODDIR": "support", "TEST_AUXMODFILES": "alpha.c", "EXT_TO_FE": "c:CC",
               "CTI_OPT_SIGN": "-", "OPT_LEVEL": "0"},
    )
    assert result.returncode != 0 and "linked auxiliary workspace directory" in result.stderr, result
    assert not trace.exists() and list(retained.iterdir()) == [previous]
    assert previous.read_text() == "older auxiliary diagnostics\n"
    return "refused to build through a linked workspace directory and preserved its target"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-auxiliary-build-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "ordered_files": build_and_replay(root / "ordered", args.classic_home, "support",
                                              ["omega.c", "alpha.c"], ["omega.c", "alpha.c"]),
            "automatic_order": build_and_replay(root / "automatic", args.classic_home, "support [CPU]/module dir",
                                                None, ["alpha.c", "omega.c", "quoted file's.c"]),
            "saved_replay": "compile, link, run and compare succeeded after scratch removal and workspace relocation",
            "preparation_failure": failed_preparation(root / "failed", args.classic_home),
            "linked_destination": linked_destination(root / "linked", args.classic_home),
        }
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
