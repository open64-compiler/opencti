"""Exercise Classic campaign selection, source discovery, and baseline search."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, regression_setup
from option_layers import perl, values, write
from script_invocation import MERGED_OUTPUT, UNIT as SCRIPT_UNIT, prepare as prepare_script


def selected_units(home, root, selection, **overrides):
    work = root / "report"
    work.mkdir(exist_ok=True)
    return perl(home, root, '''
use lib "$ENV{CTI_HOME}/Scripts";
use generateUnitList;
print encode_json([generateUnitList()]);
''', TEST_WORK_DIR=str(work), SELECTIONS=selection, **overrides)


def make_unit(root, name):
    (root / "groups" / name / "Src").mkdir(parents=True)


def make_executable(path, content):
    command = write(path, "#!/bin/sh\n" + content)
    command.chmod(0o755)
    return command


def root_selection(root, home):
    for name in ("Outer/First", "Outer/Second", "Other/Only"):
        make_unit(root, name)
    write(root / "groups/tmconfig", 'CHILDREN="Outer\tOther "\n')
    write(root / "groups/Outer/tmconfig", 'CHILDREN=" First/\t Second  "\n')
    write(root / "groups/Other/tmconfig", "CHILDREN=Only\n")
    result = selected_units(home, root, " \t.all.\t ")
    assert values(result) == ["Other/Only", "Outer/First", "Outer/Second"], result
    return "expanded a padded .all. selection and tab-delimited nested CHILDREN in Classic order"


def repeated_units(root, home):
    unit = regression_setup(root, ("first",))
    shutil.copytree(unit, unit.parent / "Second")
    with (unit.parent / "tmconfig").open("a") as stream:
        stream.write("\nCHILDREN=GeneratedHooks Second\n")
    work, log = run_driver(root, home, f"Regression {REGRESSION}/ {REGRESSION}", "campaign")
    assert (work / "TMUnits").read_text().splitlines() == [
        f"1  {REGRESSION}", "2  Regression/Second",
    ], log
    assert "TOTAL TESTS=2,  PASS=2,  FAIL=0" in log, log
    return "allocated one ID and ran each case once when group and explicit unit selections overlapped"


def skipped_groups(root, home):
    for name in ("Outer/Inner/Case", "Outer/Inner-copy/Case", "Outer/Standalone"):
        make_unit(root, name)
    write(root / "groups/Outer/tmconfig", 'CHILDREN="Inner Inner-copy Standalone"\n')
    for name in ("Inner", "Inner-copy"):
        write(root / "groups/Outer" / name / "tmconfig", "CHILDREN=Case\n")
    output = selected_units(home, root, "./Outer// ./Outer/Inner//Case/",
                            SKIP_SELECTIONS="./Outer//Inner//")
    assert values(output) == ["Outer/Inner-copy/Case", "Outer/Standalone"], output
    return "pruned the selected subgroup and its explicitly named descendant without skipping a neighboring group"


def child_overrides(root, home):
    folder = "Outer/Group[1]"
    for child in ("Default", "Legacy", "Selected"):
        make_unit(root, f"{folder}/{child}")
    write(root / f"groups/{folder}/tmconfig", "CHILDREN=Default\n")
    neighbor = "Outer/Group_1_"
    make_unit(root, f"{neighbor}/Nearby")
    exact = {"Outer_Group[1]_CHILDREN": " Legacy\t Selected  "}
    other = {"Outer_Group_1__CHILDREN": "Nearby"}
    assert values(selected_units(home, root, folder, **exact, **other)) == [
        f"{folder}/Legacy", f"{folder}/Selected",
    ]
    assert values(selected_units(home, root, neighbor, **exact, **other)) == [f"{neighbor}/Nearby"]
    assert values(selected_units(home, root, folder, **{"Outer_Group[1]_CHILDREN": ""})) == []
    return "used whitespace-delimited literal group overrides, kept neighboring scopes separate, and honored an empty override"


def bounded_hierarchy(root, home):
    make_unit(root, "Loop/Valid")
    make_unit(root, "Outside")
    write(root / "groups/Loop/tmconfig", 'CHILDREN="Back ../Outside Valid"\n')
    (root / "groups/Loop/Back").symlink_to(".", target_is_directory=True)
    result = selected_units(home, root, "Loop /absolute-selection")
    assert values(result) == ["Loop/Valid"], result
    errors = (root / "report/log.errmsg").read_text()
    assert "cyclic or unresolved Classic group: Loop/Back" in errors, errors
    assert "Invalid CHILDREN entry for Loop: ../Outside" in errors, errors
    assert "Invalid unit or group selection: /absolute-selection" in errors, errors

    campaign = root / "empty"
    regression_setup(campaign, ("first",))
    _, log = run_driver(campaign, home, "Missing", "none")
    saved = (campaign / "none.tm.log").read_text()
    assert "Unknown unit or group: Missing" in saved and "No unit selected" in saved, log
    assert "TOTAL TESTS=0" in saved and "# End Time was" in saved, log
    return "stopped a symlink loop and invalid relative selections and retained the reason for a campaign with no units"


def source_kind(root, home):
    unit = regression_setup(root, ("first",))
    source = unit / "Src"
    (source / "directory.c").mkdir()
    (source / "directory.list").mkdir()
    linked = write(root / "shared source.c", (source / "first.c").read_text())
    (source / "linked.c").symlink_to(linked)
    shutil.copy2(unit / "Masters/first.out", unit / "Masters/linked.out")
    work, log = run_driver(root, home, REGRESSION, "campaign")
    cases = (work / "TMmsgs/enumfile.1").read_text().splitlines()
    assert set(cases) == {f"{REGRESSION}/first.c", f"{REGRESSION}/linked.c"}, log
    assert verdict(work, REGRESSION, "linked") == "SuccessExec", log
    assert "TOTAL TESTS=2,  PASS=2,  FAIL=0" in log, log
    return "ignored directories with source and list suffixes while compiling a valid symlinked source"


def helper_fallback(root):
    path = root / "fallback-bin"
    make_executable(path / "python3", '''
case "$2" in
    */locate_master.py|*/refine_test_list.py) exit 7 ;;
esac
exec /usr/bin/python3 "$@"
''')
    return str(path) + ":" + os.environ["PATH"]


def case_filters(root, home):
    basic = root / "regression"
    regression_setup(basic, ("keep", "omit", "unused"))
    work, log = run_driver(basic, home, REGRESSION, "campaign", overrides={
        "TESTS": "keep.c omit.c",
        "SKIP_SELECTIONS": f"./{REGRESSION}//omit.c/ Other/keep.c",
    })
    assert (work / "TMmsgs/enumfile.1").read_text() == f"{REGRESSION}/keep.c\n", log
    assert "TOTAL TESTS=1,  PASS=1,  FAIL=0" in log, log

    scripted = root / "script"
    prepare_script(scripted, check_exit=False)
    source = scripted / "groups" / SCRIPT_UNIT / "Src"
    (source / "omit").mkdir()
    write(source.parent / "Masters/omit.out", MERGED_OUTPUT.decode())
    make_executable(scripted / "collector.sh", 'printf "case\nomit\n"\n')
    result, log = run_driver(scripted, home, SCRIPT_UNIT, "campaign", overrides={
        "TESTS": "case omit",
        "SKIP_SELECTIONS": f"./{SCRIPT_UNIT}//omit/",
    })
    assert (result / "TMmsgs/enumfile.1").read_text() == f"{SCRIPT_UNIT}/case\n", log
    assert "TOTAL TESTS=1,  PASS=1,  FAIL=0" in log, log

    probe = r'''
use refineTestList;
my @cases = qw(omit.z keep.z keep.z);
print encode_json([filterTestList("Suite/Unit", \@cases)]);
'''
    settings = {"TESTS": "keep.z omit.z", "SKIP_SELECTIONS": "./Suite//Unit/omit.z/"}
    assert values(perl(home, root, probe, **settings)) == ["keep.z", "keep.z"]
    assert values(perl(home, root, probe, PATH=helper_fallback(root), **settings)) == ["keep.z", "keep.z"]
    return "kept regression and script enumeration in sync with exact TESTS and canonical qualified skips, including the Perl fallback"


def compiler_map(root, home):
    unit = regression_setup(root, ("first",))
    write(unit / "Src/other.cc", "#error C++ source must stay outside this C selection\n")
    work, log = run_driver(root, home, REGRESSION, "campaign",
                           overrides={"EXT_TO_FE": "  c:CC\tcc:CXX  ", "LANG_TYPE": " \tC\t "})
    assert (work / "TMmsgs/enumfile.1").read_text() == f"{REGRESSION}/first.c\n", log
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    reader = 'use extToCompiler; print encode_json([extToCompiler("first.c"), extToCompiler("input.unknown")]);'
    assert values(perl(home, root, reader, EXT_TO_FE="c:CC\tcc:CXX", TEST_LANG="FC")) == ["CC", "FC"]
    malformed = perl(home, root, reader, EXT_TO_FE="c:CC cc:CXX!")
    assert malformed.returncode == 17 and "can't parse entry cc:CXX!" in malformed.stderr, malformed
    return "used a tab-delimited C/C++ mapping for real GCC discovery and compilation and rejected partial mapping tokens"


def qualifier_fields(root, home):
    source = root / "suite/Src"
    source.mkdir(parents=True)
    masters = source.parent / "Masters"
    for name in ("probe.dbg.err", "probe.gcc.dbg.err"):
        write(masters / name, "qualified baseline\n")
    command = 'use locateMaster; print encode_json([locateMaster("probe",$ARGV[0],"err","Q",$ARGV[1])]);'
    settings = {
        "MASTER_FILE_PATH": "../Masters", "Q": " \tCOMPILER_VERSION\t  MODE ",
        "COMPILER_VERSION": "gcc", "MODE": "dbg",
    }
    for path in (os.environ["PATH"], helper_fallback(root)):
        for frontend, stem in (("FC", "probe.dbg"), ("CC", "probe.gcc.dbg")):
            path_to_master = f"{source}/../Masters/{stem}.err"
            observed = values(perl(home, root, command, frontend, source, PATH=path, **settings))
            assert observed == [path_to_master, path_to_master, stem + ".err.master", ""], observed
    return "resolved tab-separated diagnostic qualifiers and kept the Fortran compiler-version exception in both lookup paths"


def master_paths(root, home):
    unit = regression_setup(root, ("first",))
    source = unit / "Src"
    decoy = write(source / "first.out", "source-directory decoy\n")
    late = write(unit / "Other/first.out", "later master decoy\n")
    master = unit / "Masters/first.out"
    command = 'use locateMaster; print encode_json([locateMaster("first","CC","out","Q",$ARGV[0])]);'
    setting = "  \t../Masters  ../Other  "
    for path in (os.environ["PATH"], helper_fallback(root)):
        observed = values(perl(home, root, command, source, PATH=path, MASTER_FILE_PATH=setting))
        assert observed[:2] == [f"{source}/../Masters/first.out"] * 2, observed
        empty = perl(home, root, command, source, PATH=path, MASTER_FILE_PATH=" \t  ")
        assert empty.returncode == 17 and "no setting for MASTER_FILE_PATH" in empty.stderr, empty
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides={"MASTER_FILE_PATH": setting})
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    original = work / REGRESSION
    copied = root / "compare copy"
    shutil.copytree(original, copied, symlinks=True)
    command = subprocess.run(["/bin/sh", "./first.compare-out.sh"], cwd=copied,
                             text=True, capture_output=True, timeout=20)
    assert command.returncode == 0 and verdict(work, REGRESSION, "first") == "SuccessExec", command
    assert master.read_text() == "ran test\n"
    assert decoy.read_text() == "source-directory decoy\n" and late.read_text() == "later master decoy\n"
    return "kept ordered master search literal, skipped empty fields, and replayed comparison in a copy with the original master intact"


CHECKS = (
    root_selection, repeated_units, skipped_groups, child_overrides, bounded_hierarchy,
    source_kind, case_filters, compiler_map, qualifier_fields, master_paths,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-classic-selection-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {"platform": f"{os.uname().sysname}/{os.uname().machine}"}
        for check in CHECKS:
            evidence[check.__name__] = check(root / check.__name__, args.classic_home)
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
