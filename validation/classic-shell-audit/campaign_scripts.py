"""Verify confirmed Classic campaign callers in disposable source and work trees."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
LNO = ROOT / "cti_groups/Regression/lno"
PERF = ROOT / "cti_groups/Perf"


def run(argv, cwd, env=None):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


def classic_filter(root):
    root.mkdir()
    source = root / "lno"
    for name in ("Src/bug15158.c", "Src/bug15158.tmconfig", "Masters/bug15158.err"):
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(LNO / name, target)
    master = (source / "Masters/bug15158.err").read_bytes()
    filter_path = ROOT / "Scripts/utils/zinRegression15158.sh"
    sample = root / "-compiler diagnostics.err"
    raw = b"unrelated warning\n" + master + b"additional information\n"
    sample.write_bytes(raw)
    direct = run([filter_path, sample.name], root)
    assert (direct.returncode, direct.stdout.encode(), direct.stderr) == (0, master, ""), direct
    assert sample.read_bytes() == raw
    missing = run([filter_path, root / "missing diagnostic"], root)
    assert missing.returncode > 1 and missing.stdout == "" and missing.stderr, missing

    tools = root / "tools"
    tools.mkdir()
    for name in ("mv", "rm", "uname", "date"):
        tool = shutil.which(name)
        assert tool, name
        (tools / name).symlink_to(tool)
    perl = shutil.which("perl")
    assert perl
    env = {**os.environ, "CTI_HOME": str(ROOT), "CTI_TOOLDIR": str(tools),
           "CTI_SHELL": "/bin/sh", "CTI_PERL": perl, "EXT_TO_FE": "c:CC",
           "MASTER_FILE_PATH": "../Masters", "ERROR_COMPARE_SCRIPT": "errDiff.pl",
           "ERROR_OUTPUT_QUALIFIERS": "", "ERROR_MASTER_EMPTY": "false"}
    generate = r'''
generateCompareScript("compare.sh", "bug15158", "bug15158.c", $ARGV[0],
    "bug15158.err", "err", "ERROR_OUTPUT_QUALIFIERS", "ERROR_MASTER_EMPTY",
    "NoMasterErr", "ERROR_FILTERS", "ERROR_COMPARE_SCRIPT", "");
'''
    outcomes = {}
    for name, contents, verdict in (
        ("matching_notice", raw, None),
        ("missing_notice", b"unrelated warning\n", "DiffCcLdMsg"),
        ("missing_raw_diagnostic", None, "FilterInternalError"),
    ):
        work = root / name
        work.mkdir()
        configured = run(["/bin/sh", "-c", 'set -a; . "$1"; shift; exec "$@"', "configure",
                          source / "Src/bug15158.tmconfig", perl, "-I", ROOT / "Scripts/drivers/lib",
                          "-MgenerateCompareScript", "-e", generate, source / "Src"], work, env)
        assert configured.returncode == 0, configured
        assert "zinRegression15158.sh" in (work / "compare.sh").read_text()
        if contents is not None:
            (work / "bug15158.err").write_bytes(contents)
        result = run(["/bin/sh", "compare.sh"], work, env)
        marker = work / "bug15158.result"
        if verdict is None:
            assert result.returncode == 0 and not marker.exists(), result
            assert (work / "bug15158.err").read_bytes() == master
        else:
            assert result.returncode == 1 and marker.read_text().strip() == verdict, result
        if contents is not None:
            assert (work / "bug15158.raw.err").read_bytes() == contents
        outcomes[name] = verdict or "pass"
    assert (source / "Masters/bug15158.err").read_bytes() == master
    return outcomes


def perf_campaign(root):
    source = root / "source tree's" / "Perf"
    shutil.copytree(PERF, source, symlinks=True)
    src = source / "ex1/Src"
    env = {**os.environ, "UNITSRCPATH": str(src), "SIMULATOR": ""}
    env.pop("SPECIN", None)
    env.pop("SPECOUT", None)

    def new_work(name):
        work = root / name
        shutil.copytree(src, work, ignore=shutil.ignore_patterns("bin"))
        (work / "bin").symlink_to(src / "bin", target_is_directory=True)
        return work

    def validate(work, *settings, environment=env):
        return run(["make", "-f", "Makefile.perf", "validate", *settings], work, environment)

    outcomes = {}
    for dataset in ("test", "train", "ref"):
        work = new_work(f"working {dataset}")
        if dataset in {"test", "train"}:
            # The real-hardware test/train caller prepares an empty marker before
            # invoking the local run wrapper.
            (work / "compare.results").touch()
        result = validate(work, f"SPECIN={dataset}") if dataset != "ref" else validate(work)
        assert result.returncode == 0, (dataset, result)
        assert (work / "compare.results").read_bytes() == b""
        assert (work / "run/00000001/ex1.out").read_bytes() == (src / f"data/{dataset}/output/ex1.out").read_bytes()
        assert (work / "run/00000001/ex1.err").read_bytes() == b""
        recipe = work / f"run.{dataset}.sh"
        assert recipe.is_file() and os.access(recipe, os.X_OK)
        replay = new_work(f"replay {dataset}")
        shutil.copy2(work / "ex1", replay)
        restored = run(["/bin/sh", recipe], replay, env)
        assert restored.returncode == 0 and (replay / "compare.results").read_bytes() == b"", restored
        outcomes[dataset] = "matches tracked output"

    work = new_work("different reference dataset")
    result = validate(work, "SPECIN=test", "SPECOUT=train")
    assert result.returncode == 0 and (work / "compare.results").read_bytes().startswith(b"diff failed"), result
    assert (work / "run/00000001/ex1.out").read_bytes() == (src / "data/test/output/ex1.out").read_bytes()
    assert (work / "run.test.train.sh").is_file()
    outcomes["different_output_dataset"] = "mismatch marker"

    work = new_work("simulator failure")
    failed = validate(work, "SPECIN=test", environment={**env, "SIMULATOR": "/bin/false"})
    assert failed.returncode != 0 and (work / "run/ex1.err").is_file(), failed
    assert not (work / "run/00000001").exists() and not (work / "compare.results").exists()
    preserved = work / "run/ex1.err"
    preserved.write_text("saved failure\n")
    (work / "ex1").write_bytes(b"saved compiler artifact")
    rerun = validate(work, "SPECIN=test")
    assert rerun.returncode != 0 and preserved.read_text() == "saved failure\n", rerun
    assert (work / "ex1").read_bytes() == b"saved compiler artifact"
    outcomes["benchmark_failure"] = "failed and kept run evidence across attempted reuse"

    work = new_work("linked prior workspace")
    (work / "run").symlink_to(preserved.parent, target_is_directory=True)
    rejected = validate(work, "SPECIN=test")
    assert rejected.returncode != 0 and (work / "run").is_symlink(), rejected
    assert preserved.read_text() == "saved failure\n"
    assert not (work / "compare.results").exists()
    outcomes["linked_workspace"] = "failed and kept the existing link and evidence"

    work = new_work("missing master")
    (work / "data/test/output/ex1.out").unlink()
    result = validate(work, "SPECIN=test")
    assert result.returncode != 0 and (work / "run/00000001/ex1.out").is_file(), result
    assert not (work / "compare.results").exists()
    outcomes["missing_master"] = "failed and kept output"

    work = new_work("recipe generation failure")
    result = validate(work, "SPECIN=test", environment={**env, "UNITSRCPATH": str(root / "missing/Src")})
    assert result.returncode != 0 and not (work / "run.test.sh").exists(), result
    assert not list(work.glob(".run-recipe.*")) and not (work / "run").exists()
    outcomes["generation_failure"] = "failed without publishing a partial recipe"
    return outcomes


def classic_perf_driver(root, home):
    groups = root / "groups"
    shutil.copytree(PERF, groups / "Perf", symlinks=True)
    options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    options += (
        f"\nexport CTI_GROUPS={groups}\nexport SELECTIONS=Perf/ex1\n"
        "export DTM_USE_REAL_WORKDIR=true\nexport CXX=/usr/bin/g++\nexport CLEAN=false\n"
    )
    optfile = root / "perf.opt"
    optfile.write_text(options)
    user_home = root / "home"
    user_home.mkdir()
    env = {**os.environ, "CTI_HOME": str(home), "HOME": str(user_home)}
    for prefix in ("", "Perf_", "Perf_ex1_"):
        env.pop(prefix + "SPECIN", None)
        env.pop(prefix + "SPECOUT", None)
    data = groups / "Perf/ex1/Src/data"

    outcomes = {}
    for case, input_override, output_override in (
        ("default_ref", None, None),
        ("test_input_only", "test", None),
        ("train_input_only", "train", None),
        ("test_explicit_train_output", "test", "train"),
        ("train_explicit_test_output", "train", "test"),
    ):
        work = root / case
        options = []
        if input_override:
            options.extend(("-x", f"Perf_ex1_SPECIN={input_override}"))
        if output_override:
            options.extend(("-x", f"Perf_ex1_SPECOUT={output_override}"))
        outcome = run(["/usr/bin/perl", home / "bin/TM.pl", "-nod", "-nomail", "-f", optfile,
                       "-w", work, "-l", root / f"{case}.log", *options, "run"], root, env)
        unit = work / "Perf/ex1"
        result = unit / "ex1.result"
        assert outcome.returncode == 0 and result.is_file(), (case, outcome)
        observed = result.read_text().strip()
        verdict = "DiffPgmOut" if output_override else "SuccessExec"
        report = (unit / "compare.results").read_bytes()
        assert observed == verdict, (case, observed, report)

        input_data = input_override or "ref"
        expected_output = (data / input_data / "output/ex1.out").read_bytes()
        assert (unit / "run/00000001/ex1.out").read_bytes() == expected_output, case
        if output_override:
            output_master = (data / output_override / "output/ex1.out").read_bytes().rstrip(b"\n")
            assert b"> " + output_master + b"\n" in report, (case, report)
            assert (unit / f"run.{input_data}.{output_override}.sh").is_file(), case
        else:
            assert report == b"" and (unit / f"run.{input_data}.sh").is_file(), (case, report)
        outcomes[case] = observed
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", type=Path, help="configured Classic checkout in the legacy Docker fixture")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-campaign-shell-", dir="/tmp") as work:
        root = Path(work)
        results = {"platform": f"{os.uname().sysname}/{os.uname().machine}",
                   "lno_filter": classic_filter(root / "filter"),
                   "perf_ex1": perf_campaign(root / "perf")}
        if args.classic_home:
            results["perf_ex1_classic_driver"] = classic_perf_driver(root / "driver", args.classic_home.resolve())
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
