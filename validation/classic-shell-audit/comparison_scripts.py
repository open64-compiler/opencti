"""Verify Classic comparison recipes through their confirmed callers."""

import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from campaign_scripts import LNO, run
from collection_scripts import FIXTURES, ROOT, run_driver, verdict
from remote_recipes import executable


def fingerprint(work, *filenames):
    return {name: (work / name).read_bytes() for name in filenames}


def diagnostic_compare(root, home):
    src = root / "lno source's" / "Src"
    src.mkdir(parents=True)
    master = src.parent / "Masters/bug15158.err"
    master.parent.mkdir()
    shutil.copy2(LNO / "Src/bug15158.tmconfig", src)
    shutil.copy2(LNO / "Masters/bug15158.err", master)
    expected = master.read_bytes()
    work = root / "diagnostic replay"
    work.mkdir()
    env = {
        **os.environ, "CTI_HOME": str(home), "CTI_TOOLDIR": "/bin", "CTI_SHELL": "/bin/sh",
        "CTI_PERL": "/usr/bin/perl", "EXT_TO_FE": "c:CC", "MASTER_FILE_PATH": "../Masters",
        "ERROR_COMPARE_SCRIPT": "errDiff.pl", "ERROR_OUTPUT_QUALIFIERS": "", "ERROR_MASTER_EMPTY": "false",
    }
    recipe = r'''
generateCompareScript("compare.sh", "bug15158", "bug15158.c", $ARGV[0],
    "bug15158.err", "err", "ERROR_OUTPUT_QUALIFIERS", "ERROR_MASTER_EMPTY",
    "NoMasterErr", "ERROR_FILTERS", "ERROR_COMPARE_SCRIPT", "");
'''
    configured = run(
        ["/bin/sh", "-c", 'set -a; . "$1"; shift; exec "$@"', "configure",
         src / "bug15158.tmconfig", "/usr/bin/perl", "-I", home / "Scripts/drivers/lib",
         "-MgenerateCompareScript", "-e", recipe, src],
        work, env,
    )
    assert configured.returncode == 0, configured
    (work / "bug15158.err").write_bytes(b"original diagnostic with no vectorization notice\n")
    normal = run(["/bin/sh", "compare.sh"], work, env)
    assert normal.returncode == 1 and (work / "bug15158.result").read_text().strip() == "DiffCcLdMsg", normal
    originals = fingerprint(work, "bug15158.err", "bug15158.raw.err", "bug15158.err.diff", "bug15158.result")

    alternate = work / "-replacement [diagnostic] 'one'.err"
    raw = b"noise\n" + expected
    alternate.write_bytes(raw)
    alternate.chmod(0o444)
    replay = run(["/bin/sh", "compare.sh", alternate.name], work, env)
    assert replay.returncode == 0, replay
    sealed, = work.glob(".cti-compare.*")
    assert (sealed / "bug15158.raw.err").read_bytes() == raw
    assert (sealed / "bug15158.err").read_bytes() == expected
    assert (sealed / "bug15158.err.diff").read_bytes() == b""
    assert alternate.read_bytes() == raw and not (work / (alternate.name + ".diff")).exists()
    assert fingerprint(work, *originals) == originals

    (work / "bug15158.err").unlink()
    (work / "bug15158.raw.err").write_bytes(expected)
    missing = run(["/bin/sh", "compare.sh"], work, env)
    assert missing.returncode == 1 and (work / "bug15158.result").read_text().strip() == "FilterInternalError", missing
    assert not (work / "bug15158.err").exists()
    assert (work / "bug15158.raw.err").read_bytes() == expected
    current = work / "bug15158.err"
    saved_raw = work / "bug15158.raw.err"
    current.write_bytes(raw)
    saved_raw.unlink()
    saved_raw.mkdir()
    blocked = run(["/bin/sh", "compare.sh"], work, env)
    assert blocked.returncode == 1 and (work / "bug15158.result").read_text().strip() == "FilterInternalError", blocked
    assert current.read_bytes() == raw and not list(saved_raw.iterdir())
    saved_raw.rmdir()

    retained = root / "retained linked output"
    retained.write_bytes(b"older diagnostic evidence")
    (work / "bug15158.err.filt.1").symlink_to(retained)
    linked = run(["/bin/sh", "compare.sh"], work, env)
    assert linked.returncode == 1 and (work / "bug15158.result").read_text().strip() == "FilterInternalError", linked
    assert saved_raw.read_bytes() == raw and retained.read_bytes() == b"older diagnostic evidence"
    assert master.read_bytes() == expected
    return {
        "default_mismatch": "DiffCcLdMsg",
        "alternate": "matched after filtering",
        "missing_current": "FilterInternalError",
        "blocked_raw_destination": "FilterInternalError with current input preserved",
        "linked_filter_output": "FilterInternalError with link target preserved",
    }


def runtime_compares(root, home):
    shutil.copytree(FIXTURES / "groups", root / "groups")
    (root / "home").mkdir()
    script = root / "groups/ScriptSuites/Filtered"
    adoption = ROOT / "validation/phase0/adoption-fixtures/script"
    shutil.copytree(adoption / "Src", script / "Src")
    shutil.copy2(adoption / "invoke.sh", script / "Src")
    (script / "Masters").mkdir()
    master = script / "Masters/case.out"
    expected = b"normalized-script-output\n"
    master.write_bytes(expected)
    first = root / "first.sh"
    second = root / "second.sh"
    executable(first, 'exec sed "s/^replacement-/intermediate-/" "$1"\n')
    executable(second, 'exec sed "s/^intermediate-script-input$/normalized-script-output/" "$1"\n')
    filters = " ".join(f"../../../..{path}" for path in (first, second))
    (script.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        "SCRIPT_TEST_COLLECTION_HOOK=../../../../src/validation/phase0/adoption-fixtures/script/collect.sh\n"
        "SCRIPT_TEST_INVOKER=./invoke.sh\n"
        "TEST_AUXFILES=invoke.sh\n"
        "RUN_TESTS_CHECK_EXIT=false\n"
        "MASTER_FILE_PATH=../Masters\n"
        "OUTPUT_COMPARE=true\n"
        f'OUTPUT_FILTERS="{filters}"\n'
    )
    selection = "Regression/FT03 Regression/FT03NoMaster ScriptSuites/Filtered"
    campaign, log = run_driver(root, home, selection, "campaign")
    assert verdict(campaign, "Regression/FT03NoMaster", "absent_master") == "NoMasterOut", log
    assert verdict(campaign, "Regression/FT03", "output_mismatch") == "DiffPgmOut", log
    assert verdict(campaign, "ScriptSuites/Filtered", "case") == "DiffPgmOut", log
    scripted = campaign / "ScriptSuites/Filtered"
    regression = campaign / "Regression/FT03"
    script_artifacts = fingerprint(scripted, "case.out", "case.raw.out", "case.out.diff", "case.result")
    regression_artifacts = fingerprint(
        regression, "output_mismatch.out", "output_mismatch.out.diff", "output_mismatch.result")
    inputs = root / "read only [inputs]"
    inputs.mkdir()
    filtered = inputs / "replacement 'script'.out"
    unfiltered = inputs / "replacement 'regression'.out"
    wrong = inputs / "unmatched script.out"
    alternate_inputs = {filtered: b"replacement-script-input\n", unfiltered: b"expected\n", wrong: b"wrong\n"}
    for path, content in alternate_inputs.items():
        path.write_bytes(content)
        path.chmod(0o444)
    inputs.chmod(0o555)
    try:
        matched = run(["./case.compare-out.sh", filtered], scripted)
        assert matched.returncode == 0, matched
        replay, = scripted.glob(".cti-compare.*")
        assert (replay / "case.out.filt.1").read_bytes() == b"intermediate-script-input\n"
        assert (replay / "case.out").read_bytes() == expected
        assert (replay / "case.out.diff").read_bytes() == b""

        plain = run(["./output_mismatch.compare-out.sh", unfiltered], regression)
        assert plain.returncode == 0, plain
        replay, = regression.glob(".cti-compare.*")
        assert (replay / "output_mismatch.out.diff").read_bytes() == b""
        assert fingerprint(scripted, *script_artifacts) == script_artifacts
        assert fingerprint(regression, *regression_artifacts) == regression_artifacts

        mismatch = run(["./case.compare-out.sh", wrong], scripted)
        assert mismatch.returncode == 1, mismatch
        assert any((trial / "case.result").read_text().strip() == "DiffPgmOut"
                   for trial in scripted.glob(".cti-compare.*"))
        reports = [(trial / "case.out.diff").read_text() for trial in scripted.glob(".cti-compare.*")]
        assert sum("wrong" in report and "normalized-script-output" in report for report in reports) == 1

        missing = run(["./case.compare-out.sh", inputs / "missing.out"], scripted)
        assert missing.returncode == 1, missing
        assert any((trial / "case.result").read_text().strip() == "CompareInternalError"
                   for trial in scripted.glob(".cti-compare.*"))
        assert fingerprint(scripted, *script_artifacts) == script_artifacts
        assert {path: path.read_bytes() for path in inputs.iterdir()} == alternate_inputs
        assert master.read_bytes() == expected
        assert fingerprint(scripted, "case.out", "case.raw.out", "case.out.diff") == {
            name: script_artifacts[name] for name in ("case.out", "case.raw.out", "case.out.diff")
        }
    finally:
        inputs.chmod(0o755)
    return {
        "script_default_mismatch": "DiffPgmOut",
        "script_alternate": "matched through both filters in order",
        "script_alternate_mismatch": "DiffPgmOut with private result and diff",
        "missing_alternate": "private CompareInternalError with campaign result preserved",
        "missing_master": "NoMasterOut",
        "unfiltered_regression_alternate": "matched without writing to the supplied input directory",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-compare-replay-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "diagnostic": diagnostic_compare(root / "diagnostic", args.classic_home),
            "runtime": runtime_compares(root / "runtime", args.classic_home),
        }
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
