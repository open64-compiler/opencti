"""Verify Classic configuration and regression discovery in disposable workspaces."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, regression_setup
from tm_campaign_paths import run_with_options


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def perl(home, root, code, *arguments, **overrides):
    root.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ, "CTI_HOME": str(home), "CTI_GROUPS": str(root / "groups"),
        "CTI_MSGS_FILE": str(root / "messages"), "LC_ALL": "C", **overrides,
    }
    return subprocess.run(
        ["/usr/bin/perl", "-I", home / "Scripts/drivers/lib",
         "-e", "use recordTestResult; use JSON::PP; " + code, *arguments],
        cwd=root, env=env, capture_output=True, text=True, timeout=20,
    )


def values(result):
    assert result.returncode == 0, result
    return json.loads(result.stdout)


def conditional_options(root, home):
    options = write(root / "groups/Applications/Unit [1]/tmconfig",
                    '%if CTI_TARGET_ARCH eq "fixture target"\n'
                    '%include "caller-options"\n'
                    "%else\nOPT_LEVEL=2\n%endif\n")
    write(root / "caller-options", "OPT_LEVEL=0\n")
    write(options.parent / "caller-options", "OPT_LEVEL=4\n")
    installation = root / "CTI install [1]"
    installation.symlink_to(home, target_is_directory=True)
    read = 'use customizeOptions; customizeOptions("Applications/Unit [1]", "", 0); print encode_json($ENV{OPT_LEVEL});'
    assert values(perl(installation, root, read, CTI_TARGET_ARCH='"fixture target"')) == "0"
    assert values(perl(installation, root, read, CTI_TARGET_ARCH='"other target"')) == "2"
    return "preprocessed application options through literal installation and suite paths with the original include lookup"


def failed_preprocessing(root, home):
    unit = root / "groups/Regression/Fixture"
    write(unit / "Src/pair.c", "int main(void) { return 0; }\n")
    for file, line, reader in (
        ("tmconfig", "OPT_LEVEL=1", 'use readTmConfigFile; readTmConfigFile($ARGV[0]);'),
        ("tmconfig.env", "pair: OPT_LEVEL=1", 'use readTmConfigFile; readTmConfigEnvFile($ARGV[0], "pair");'),
        ("tmconfig.list", "pair.c: pair.c suffix.c",
         'use collectTests; collectTests("Regression/Fixture", "$ENV{CTI_GROUPS}/Regression/Fixture/Src");'),
    ):
        config = write(unit / file, f"%if 1\n{line}\n%error fixture preprocessor failure\n%endif\n")
        observed = perl(home, root, reader + 'print "accepted partial records";', config,
                        LANG_TYPE="ALL", EXT_TO_FE="c:CC")
        assert observed.returncode == 17, observed
        assert "fixture preprocessor failure" in observed.stderr and str(config) in observed.stderr
        assert not observed.stdout
    return "all three configuration consumers discarded records from a preprocessor that exited nonzero"


def literal_assignments(root, home):
    config = write(root / "group settings",
                   '   # indented comment\n\n'
                   'CC_OPTIONS =  "$CTI_HOME/lib:$CTI_HOMELY:${CTI_GROUPS}/inc:${UNDECLARED}"\n'
                   'OPT_LEVEL = 0')
    reader = r'use readTmConfigFile; my %settings = readTmConfigFile($ARGV[0]); print encode_json(\%settings);'
    assert values(perl(home, root, reader, config)) == {
        "CC_OPTIONS": f"{home}/lib:$CTI_HOMELY:{root}/groups/inc:" + "${UNDECLARED}",
        "OPT_LEVEL": "0",
    }
    return "read indented comments and empty lines and expanded only complete supported variable names"


def pattern_options(root, home):
    unit = root / "groups/Regression/Fixture"
    config = write(unit / "tmconfig.env",
                   "  sample*: OPT_LEVEL=2\n   sample[1]: OPT_LEVEL=3\nsample[1]: CC_OPTIONS=-DCASE=1\n")
    write(unit / "Src/sample[1].tmconfig", "OPT_LEVEL=0\n")
    reader = '''
use customizeOptions;
customizeOptions("Regression/Fixture", $ARGV[0], 0);
print encode_json([$ENV{OPT_LEVEL}, $ENV{CC_OPTIONS}]);
'''
    assert values(perl(home, root, reader, "sample[1].c")) == ["0", "-DCASE=1"]
    assert values(perl(home, root, reader, "sample1.c")) == ["2", None]
    config.write_text("sample*: OPT_LEVEL=2\nsample[1] OPT_LEVEL=3\n")
    invalid = perl(home, root, reader, "sample[1].c")
    assert invalid.returncode == 17 and "tmconfig.env line 2" in invalid.stderr, invalid
    return "matched indented wildcard and literal bracket selectors, kept exact-test precedence and reported malformed selectors"


def multi_source_enumeration(root, home):
    unit = regression_setup(root, ("first", "second"))
    source = unit / "Src"
    write(unit / "tmconfig.list",
          "%if defined CTI_TARGET_COMPILER\nfirst.c: first.c shared.c\nsecond.c: second.c shared.c\n%endif\n")
    for name, flag in (("first", 7), ("second", 8)):
        write(source / f"{name}.c",
              f'#include <stdio.h>\n#if CASE_FLAG != {flag}\n#error wrong case options\n#endif\n'
              'int shared(void);\nint main(void) { puts("ran test"); return shared() != 7; }\n')
    write(source / "shared.c", "int shared(void) { return 7; }\n")
    write(unit / "tmconfig.env", "  *: CC_OPTIONS=-DCASE_FLAG=8\n")
    write(source / "first.tmconfig", "CC_OPTIONS=-DCASE_FLAG=7\n")

    work, log = run_driver(root, home, REGRESSION, "live")
    assert sorted((work / "TMmsgs/enumfile.1").read_text().splitlines()) == [
        f"{REGRESSION}/first.c", f"{REGRESSION}/second.c",
    ], log
    assert "TOTAL TESTS=2,  PASS=2,  FAIL=0" in log, log
    for case in ("first", "second"):
        assert verdict(work, REGRESSION, case) == "SuccessExec", log
    replay = root / "saved copy"
    work_unit = work / REGRESSION
    shutil.copytree(work_unit, replay, symlinks=True)
    before = {path.name: path.read_bytes() for path in work_unit.glob("*.result")}
    result = subprocess.run(["/bin/sh", "first.compile.sh"], cwd=replay,
                            capture_output=True, text=True, timeout=25)
    assert result.returncode == 0, result
    assert {path.name: path.read_bytes() for path in work_unit.glob("*.result")} == before
    return "enumerated both explicit GCC cases with shared support, applied each case's options, and rebuilt a saved recipe in a copy"


def scoped_names(root, home):
    reader = '''
use customizeOptions;
customizeOptions("Regression/Group[1]", "", 1);
print STDERR "$ENV{OPT_LEVEL}\n";
customizeOptions("Regression/Group[1]", $ARGV[0], 0);
print encode_json($ENV{CC_OPTIONS});
'''
    overrides = {
        "OPT_LEVEL": "2", "Regression_Group_1__OPT_LEVEL": "0",
        "CC_OPTIONS": "default",
        "Regression_Group_1__partXone_CC_OPTIONS": "neighbor",
        "Regression_Group_1__part.one_CC_OPTIONS": "historic exact",
    }
    legacy = perl(home, root, reader, "part.one.c", **overrides)
    assert values(legacy) == "historic exact" and legacy.stderr.strip() == "0", legacy
    overrides["Regression_Group_1__part_one_CC_OPTIONS"] = "normalized"
    assert values(perl(home, root, reader, "part.one.c", **overrides)) == "normalized"
    assert values(perl(home, root, reader, "partXone.c", **overrides)) == "neighbor"
    return "applied normalized bracket and dotted-test overrides, respected historical exact keys and kept neighbors separate"


def colliding_scoped_names(root, home):
    dashed, underscored = "paired-one", "paired_one"
    unit = regression_setup(root, (dashed, underscored))
    source = unit / "Src"
    for name, choice in ((dashed, 7), (underscored, 8)):
        write(source / f"{name}.c",
              f'#include <stdio.h>\n#if CASE_FLAG != {choice}\n#error wrong case option\n#endif\n'
              'int main(void) { puts("ran test"); return 0; }\n')
    dash_options = write(source / f"{dashed}.tmconfig", "CC_OPTIONS=-DCASE_FLAG=7\n")
    override = {"Regression_GeneratedHooks_paired_one_CC_OPTIONS": "-DCASE_FLAG=8"}

    def assert_case(work, name, flag):
        assert verdict(work, REGRESSION, name) == "SuccessExec"
        environment = (work / REGRESSION / f"{name}.env").read_text()
        assert f'export CC_OPTIONS="-DCASE_FLAG={flag}"' in environment, environment

    work, log = run_driver(root, home, REGRESSION, "both", overrides=override)
    assert "TOTAL TESTS=2,  PASS=2,  FAIL=0" in log, log
    assert_case(work, dashed, 7)
    assert_case(work, underscored, 8)

    selected, log = run_driver(root, home, REGRESSION, "selected", overrides={
        **override, "TESTS": f"{dashed}.c",
    })
    assert "TOTAL TESTS=1,  PASS=1,  FAIL=0" in log, log
    assert (selected / "TMmsgs/enumfile.1").read_text() == f"{REGRESSION}/{dashed}.c\n"
    assert_case(selected, dashed, 7)

    # A literal override for the dashed basename still takes precedence over
    # its case file, even when both names belong to the same normalized key.
    dash_options.write_text("CC_OPTIONS=-DCASE_FLAG=9\n")
    explicit, explicit_log = root / "exact", root / "exact.log"
    result = run_with_options(
        root, home, root / "both.opt", explicit, explicit_log,
        "-x", "Regression_GeneratedHooks_paired-one_CC_OPTIONS=-DCASE_FLAG=7",
    )
    assert result.returncode == 0 and "TOTAL TESTS=2,  PASS=2,  FAIL=0" in explicit_log.read_text(), result
    assert_case(explicit, dashed, 7)
    assert_case(explicit, underscored, 8)
    return "kept independent GCC flags for dashed and underscored cases in full, filtered, and literal-override runs"


def iteration_options(root, home):
    unit = root / "groups/Regression/Fixture"
    write(unit / "Src/pair.tmconfig",
          "OPT_LEVEL=1\nCC_OPTIONS=-DTEST\nCXX_OPTIONS=-DCPP\n"
          'CXX_OPTIONS_QUALIFIERS="OPT_LEVEL"\n')
    reader = '''
use customizeOptions;
customizeOptions("Regression/Fixture", "", 1);
$ENV{ITERATION} = $ARGV[0];
customizeOptions("Regression/Fixture", "pair.c", 0);
print encode_json([@ENV{qw(CC_OPTIONS CXX_OPTIONS OPT_LEVEL DATA_MODE)}]);
'''
    options = {
        "MULTIPLE_ITERATIONS": "2", "DATA_MODE": "default",
        "Regression_Fixture_pair_CC_OPTIONS": "-DLOCAL",
        "Regression_Fixture_CC_OPTIONS_ITERATION_2": "-DITER",
        "Regression_Fixture_EXTRA_PRE_CC_OPTIONS_ITERATION_2": "-DPRE",
        "Regression_Fixture_EXTRA_POST_CC_OPTIONS_ITERATION_2": "-DPOST",
        "Regression_Fixture_pair_EXTRA_POST_CC_OPTIONS": "-DTAIL",
        "Regression_Fixture_pair_OPT_LEVEL_ITERATION_2": "0",
        "Regression_Fixture_pair_CXX_OPTIONS_XQUALIFIERS": "DATA_MODE",
        "Regression_Fixture_pair_DATA_MODE_ITERATION_2": "",
    }
    assert values(perl(home, root, reader, "1", **options)) == ["-DLOCAL -DTAIL", "-DCPP.1default", "1", "default"]
    assert values(perl(home, root, reader, "2", **options)) == [
        "-DPRE -DITER -DTAIL -DPOST", "-DCPP.0", "0", "",
    ]
    campaign = root / "gcc"
    regression = regression_setup(campaign, ("first",))
    write(regression / "Src/first.tmconfig", "MULTIPLE_ITERATIONS=2\n")
    work, log = run_driver(campaign, home, REGRESSION, "iterations", overrides={
        "Regression_GeneratedHooks_first_CC_OPTIONS": "-DCASE=1",
        "Regression_GeneratedHooks_CC_OPTIONS_ITERATION_2": "-DCASE=2",
        "Regression_GeneratedHooks_EXTRA_POST_CC_OPTIONS_ITERATION_2": "-DPHASE=2",
    })
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    saved = work / REGRESSION
    first, second = ((saved / f"first.iter_{i}.env").read_text() for i in (1, 2))
    assert "-DCASE=1" in first and "-DPHASE=2" not in first, first
    assert "-DCASE=2 -DPHASE=2" in second, second
    return "carried scoped iteration overrides and pre/post additions to the leaf, with empty overrides and resolved qualifiers"


CHECKS = (
    conditional_options, failed_preprocessing, literal_assignments, pattern_options,
    multi_source_enumeration, scoped_names, colliding_scoped_names, iteration_options,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-option-layers-", dir="/tmp") as tmp:
        root = Path(tmp)
        result = {"platform": f"{os.uname().sysname}/{os.uname().machine}"}
        for check in CHECKS:
            result[check.__name__] = check(root / check.__name__, options.classic_home)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
