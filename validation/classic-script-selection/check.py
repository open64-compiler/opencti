"""Compare Classic script-suite selection through the Perl and Python paths."""

import argparse
from collections import Counter
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = "9fe9a5d"
UNIT = "ScriptSuites/PythonSelection"
MODULE = "Scripts/drivers/lib/refineTestList.pm"
BRIDGE = "Scripts/drivers/lib/invokeScript.pm"
HELPER = "Scripts/drivers/lib/refine_test_list.py"
COLLECTOR = "/opt/cti/Scripts/utils/fixture-collect.sh"
SHARED = runpy.run_path(str(ROOT / "validation/classic-multisource-list/check.py"))
mount = SHARED["mount"]
snapshot = SHARED["snapshot"]

RUN = r"""mkdir -p /tmp/dTM; export PATH=/fixtures/bin:$PATH
/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f /fixtures/run.opt \
    -w /results/work -l /results/summary.log run
FIXTURE_DIRECT=duplicates TESTS='  beta.z  alpha.z alpha.z *.z ' SKIP_SELECTIONS='ScriptSuites/PythonSelection/beta.z alpha.z' \
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MrefineTestList -e '
        my @cases = qw(beta.z no.z alpha.z alpha.z);
        print map { "$_\n" } refineTestList($ARGV[0], \@cases);
    ' ScriptSuites/PythonSelection > /results/direct.out
FIXTURE_DIRECT=empty TESTS='  ' SKIP_SELECTIONS='alpha.z' \
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MrefineTestList -e '
        my @cases = qw(alpha.z beta.z);
        print map { "$_\n" } refineTestList($ARGV[0], \@cases);
    ' ScriptSuites/PythonSelection > /results/empty.out
FIXTURE_DIRECT=nul TESTS=alpha.z SKIP_SELECTIONS= \
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MrefineTestList -e '
        my @cases = ("alpha.z\0suffix");
        print map { "$_\n" } refineTestList($ARGV[0], \@cases);
    ' ScriptSuites/PythonSelection > /results/nul.out
"""


def prepare_fixture(fixture):
    unit = fixture / "groups" / UNIT
    for folder in (unit / "Src", unit / "Masters", fixture / "bin"):
        folder.mkdir(parents=True)
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=script-driver.pl\n"
        "SCRIPT_TEST_COLLECTION_HOOK=fixture-collect.sh\n"
        "SCRIPT_TEST_INVOKER=./fixture-invoke.sh\n"
        "TEST_AUXFILES=fixture-invoke.sh\n"
        "MASTER_FILE_PATH=../Masters\n"
        "OUTPUT_COMPARE=true\n"
        "RUN_TESTS_CHECK_EXIT=true\n"
    )
    (unit / "Src" / "cases").write_text("alpha.z\ngamma.z\nbeta.z\ndelta.z\n")
    for name in ("alpha", "gamma", "beta", "delta"):
        (unit / "Src" / (name + ".z")).write_text(name + "\n")
        text = "previous output" if name == "delta" else name
        (unit / "Masters" / (name + ".out")).write_text(text + "\n")
    invocation = unit / "Src" / "fixture-invoke.sh"
    invocation.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> /results/calls\nexec cat "$1"\n')
    invocation.chmod(0o755)
    collector = fixture / "fixture-collect.sh"
    collector.write_text('#!/bin/sh\nexec cat "$1/cases"\n')
    collector.chmod(0o755)
    options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    options = "\n".join(f"export SELECTIONS={UNIT}" if row.startswith("export SELECTIONS=") else row
                        for row in options.splitlines())
    (fixture / "run.opt").write_text(
        options + '\nexport TESTS="beta.z gamma.z delta.z beta.z *.z"\n'
        f'export SKIP_SELECTIONS="{UNIT}/gamma.z delta.z ScriptSuites/Other/beta.z"\n'
    )
    shim = fixture / "bin" / "python3"
    shim.write_text(
        '#!/bin/sh\n'
        'if [ "$2" = /opt/cti/Scripts/drivers/lib/refine_test_list.py ]; then\n'
        '  printf "%s:%s:%s\\n" "$3" "$4" "${FIXTURE_DIRECT:-${CTI_ENUMFILE:+enumeration}}" >> /results/refinement\n'
        'fi\n'
        'exec /usr/bin/python3 "$@"\n'
    )
    shim.chmod(0o755)


def check_lane(root, fixture, image, platform, lane):
    output = root / (lane + "-results")
    output.mkdir()
    module = root / (lane + "-module.pm")
    module.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{MODULE}"], cwd=ROOT)
                       if lane == "classic" else (ROOT / MODULE).read_bytes())
    helper = ROOT / HELPER
    if lane == "fallback":
        helper = root / "reject.py"
        helper.write_text(
            'import sys\n'
            'with open("/results/rejected", "a") as stream:\n'
            '    stream.write(f"{sys.argv[1]}:{sys.argv[2]}\\n")\n'
            'sys.stdout.buffer.write(b"forged.z\\0")\n'
            'raise SystemExit(7)\n'
        )
    command = [
        "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
        "--tmpfs", "/tmp:rw,exec,nosuid", "--workdir", "/results", "--cap-drop", "ALL",
        "--platform", platform, *mount(fixture, "/fixtures"), *mount(output, "/results", readonly=False),
        *mount(module, "/opt/cti/" + MODULE), *mount(ROOT / BRIDGE, "/opt/cti/" + BRIDGE),
        *mount(helper, "/opt/cti/" + HELPER), *mount(fixture / "fixture-collect.sh", COLLECTOR),
        image, "/bin/bash", "-ec", RUN,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, (lane, result.stdout, result.stderr)
    refined = output / "refinement"
    if lane == "classic":
        assert not refined.exists()
    else:
        observed = Counter(refined.read_text().splitlines())
        required = [f"{mode}:{UNIT}:{context}" for mode in ("include", "skip") for context in ("", "duplicates", "empty")]
        assert all(observed[key] >= 1 for key in required), (
            lane, refined.read_text(), result.stdout, result.stderr)
    if lane == "fallback":
        assert Counter((output / "rejected").read_text().splitlines()) == {f"include:{UNIT}": 4, f"skip:{UNIT}": 4}
    assert (output / "direct.out").read_text().splitlines() == ["alpha.z", "alpha.z"], lane
    assert (output / "empty.out").read_bytes() == b"", lane
    assert (output / "nul.out").read_bytes() == b"", lane
    invocations = (output / "calls").read_text().splitlines()
    assert invocations == ["delta.z", "beta.z"], (lane, invocations)
    work = output / "work" / UNIT
    verdicts = {path.stem: path.read_text().strip() for path in work.glob("*.result")}
    assert verdicts == {"beta": "SuccessExec", "delta": "DiffPgmOut"}, (lane, verdicts, result.stdout)
    assert sorted(path.stem for path in work.glob("*.invoker.sh")) == ["beta.invoker", "delta.invoker"], lane
    enum = list((output / "work").rglob("enumfile.*"))
    assert len(enum) == 1, (lane, enum)
    assert enum[0].read_text().splitlines() == [f"{UNIT}/{name}" for name in invocations], (lane, enum[0])
    return invocations, verdicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    with TemporaryDirectory(prefix="opencti-classic-script-selection-") as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture"
        prepare_fixture(fixture)
        before = snapshot(fixture)
        classic, python, fallback = [check_lane(root, fixture, image, platform, lane)
                                     for lane in ("classic", "python", "fallback")]
        assert classic == python == fallback
        assert snapshot(fixture) == before
    print(json.dumps({"platform": platform, "classic_reference": BASE, "execution_order": python[0],
                      "verdicts": python[1], "enumeration_matched_execution": True,
                      "tests_and_qualified_skip_precedence_matched": True,
                      "literal_names_and_duplicates_matched": True, "empty_selection_matched": True,
                      "unrepresentable_argv_kept_classic_selection": True,
                      "failed_helper_discarded_and_fell_back": True, "input_fixture_unchanged": True},
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
