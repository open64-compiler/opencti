"""Compare Classic .out and .err master lookup with the Python-first module."""

import argparse
from collections import Counter
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = "0cbb1e5"
UNIT = "Regression/MasterLookup"
MODULES = ("Scripts/drivers/lib/locateMaster.pm", "Scripts/drivers/lib/invokeScript.pm")
HELPER = "Scripts/drivers/lib/locate_master.py"
SHARED = runpy.run_path(str(ROOT / "validation/classic-multisource-list/check.py"))
mount = SHARED["mount"]
snapshot = SHARED["snapshot"]

RUN = r"""mkdir -p /tmp/dTM; export PATH=/fixtures/bin:$PATH
/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f /fixtures/run.opt \
    -w /results/work -l /results/summary.log run
lookup() {
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MlocateMaster -e '
        print map { unpack("H*", $_), "\n" } locateMaster(@ARGV);
    ' "$@" err QUAL /fixtures/groups/Regression/MasterLookup/Src
}
export MASTER_FILE_PATH="../First  /fixtures/absolute  "
export COMPILER_VERSION=fixture-compiler EXTRA_QUALIFIER=debug QUAL="COMPILER_VERSION EXTRA_QUALIFIER"
lookup probe FC > /results/fortran.hex
lookup probe CC > /results/c.hex
lookup absent CC > /results/absent.hex
status=0
EXTRA_QUALIFIER="embedded space" lookup bad CC > /results/bad.stdout 2> /results/bad.stderr || status=$?
printf '%s\n' "$status" > /results/bad.status
status=0
MASTER_FILE_PATH="" lookup unconfigured CC > /results/unconfigured.stdout 2> /results/unconfigured.stderr || status=$?
printf '%s\n' "$status" > /results/unconfigured.status
"""


def prepare_fixture(fixture):
    unit = fixture / "groups" / UNIT
    for path in (unit / "Src", unit / "First", unit / "Later", fixture / "absolute"):
        path.mkdir(parents=True)
    (unit.parent / "tmconfig").write_text(
        'UNIT_DRIVER=regression.pl\nMASTER_FILE_PATH="../First /fixtures/absolute ../Later"\n'
        "RUNTIME_OUTPUT_QUALIFIERS=OPT_LEVEL\nERROR_OUTPUT_QUALIFIERS=OPT_LEVEL\n"
        "RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\nOUTPUT_COMPARE=true\n"
    )
    for name in ("relative", "absolute", "missing"):
        (unit / "Src" / (name + ".c")).write_text(
            f'#include <stdio.h>\nint main(void) {{ return puts("{name}") < 0; }}\n'
        )
    (unit / "First/relative.0.out").write_text("relative\n")
    (unit / "First/absolute.out").write_text("unqualified decoy\n")
    (fixture / "absolute/relative.0.out").write_text("absolute decoy\n")
    (fixture / "absolute/absolute.0.out").write_text("absolute\n")
    (unit / "Later/absolute.0.out").write_text("later decoy\n")
    (unit / "Src/diagnostic.c").write_text('#error "fixture compile error"\n')
    (unit / "Src/diagnostic.tmconfig").write_text("CT_NEG=true\nCT_DIFF=true\nRUN_TESTS=false\n")
    (unit / "Later/diagnostic.0.err").write_text("previous qualified diagnostic\n")
    (fixture / "absolute/probe.debug.err").write_text("fortran\n")
    (fixture / "absolute/probe.fixture-compiler.debug.err").write_text("c\n")
    options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    (fixture / "run.opt").write_text("\n".join(
        f'export SELECTIONS="{UNIT}"' if row.startswith("export SELECTIONS=") else row
        for row in options.splitlines()
    ) + "\n")
    (fixture / "bin").mkdir()
    shim = fixture / "bin/python3"
    shim.write_text(
        '#!/bin/sh\n'
        'if [ "$2" = /opt/cti/Scripts/drivers/lib/locate_master.py ]; then\n'
        '  printf "%s:%s:%s\\n" "$3" "$4" "$5" >> /results/master-lookup\n'
        '  if [ "$FIXTURE_REJECT_LOOKUP" = 1 ]; then\n'
        '    printf "incorrect\\000warm\\000output\\000"\n'
        '    exit 7\n'
        '  fi\n'
        'fi\n'
        'exec /usr/bin/python3 "$@"\n'
    )
    shim.chmod(0o755)


def tuple_from(path):
    return tuple(bytes.fromhex(line) for line in path.read_text().splitlines())


def check_lane(root, fixture, image, platform, lane):
    overlay, output = root / (lane + "-modules"), root / (lane + "-results")
    overlay.mkdir()
    output.mkdir()
    command = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
               "--tmpfs", "/tmp:rw,exec,nosuid", "--workdir", "/results", "--cap-drop", "ALL",
               "--platform", platform, *mount(fixture, "/fixtures"), *mount(output, "/results", readonly=False)]
    for filename in MODULES:
        saved = overlay / Path(filename).name
        raw = (subprocess.check_output(["git", "show", f"{BASE}:{filename}"], cwd=ROOT)
               if lane == "classic" else (ROOT / filename).read_bytes())
        saved.write_bytes(raw)
        command.extend(mount(saved, "/opt/cti/" + filename))
    command.extend(mount(ROOT / HELPER, "/opt/cti/" + HELPER))
    result = subprocess.run([
        *command, "--env", "FIXTURE_REJECT_LOOKUP=" + ("1" if lane == "fallback" else "0"),
        image, "/bin/bash", "-ec", RUN,
    ], capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, (lane, result.stdout, result.stderr)
    called = output / "master-lookup"
    if lane == "classic":
        assert not called.exists()
    else:
        assert Counter(called.read_text().splitlines()) == Counter(
            ("absolute:CC:out", "relative:CC:out", "missing:CC:out", "diagnostic:CC:err",
             "probe:FC:err", "probe:CC:err", "absent:CC:err", "bad:CC:err", "unconfigured:CC:err")
        )
    work = output / "work" / UNIT
    verdicts = {path.stem: path.read_text().strip() for path in work.glob("*.result")}
    assert verdicts == {"absolute": "SuccessExec", "relative": "SuccessExec",
                        "diagnostic": "DiffCcLdMsg", "missing": "NoMasterOut"}, (lane, verdicts, result.stdout)
    source = f"/fixtures/groups/{UNIT}/Src"
    expected = {"absolute.out": "/fixtures/absolute/absolute.0.out",
                "relative.out": f"{source}/../First/relative.0.out",
                "diagnostic.err": f"{source}/../Later/diagnostic.0.err",
                "missing.out": f"{source}/../First/missing.0.out"}
    for name, target in expected.items():
        qualified = name.replace(".", ".0.")
        assert str((work / (qualified + ".master")).readlink()) == target, (lane, name)
        assert str((work / (name + ".master")).readlink()) == target, (lane, name)
    assert (b'could not locate master "missing.0.out" in:  ' + source.encode() + b"/../First "
            in (work / "missing.compare-out.sh").read_bytes())
    for lang, basename in (("fortran", "probe.debug.err"), ("c", "probe.fixture-compiler.debug.err")):
        target = f"/fixtures/absolute/{basename}".encode()
        assert tuple_from(output / (lang + ".hex")) == (target, target, (basename + ".master").encode(), b"")
    assert tuple_from(output / "absent.hex") == (
        b"", f"{source}/../First/absent.fixture-compiler.debug.err".encode(),
        b"absent.fixture-compiler.debug.err.master",
        (f'could not locate master "absent.fixture-compiler.debug.err" in:  '
         f"{source}/../First {source}/ /fixtures/absolute").encode(),
    )
    diagnostics = {}
    for name, phrase in (("bad", "master name has embedded spaces"),
                         ("unconfigured", "no setting for MASTER_FILE_PATH variable")):
        assert (output / (name + ".stdout")).read_bytes() == b""
        assert (output / (name + ".status")).read_text() == "17\n"
        diagnostics[name] = (output / (name + ".stderr")).read_text()
        assert phrase in diagnostics[name]
    return verdicts, diagnostics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    with TemporaryDirectory(prefix="opencti-classic-master-lookup-") as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture"
        prepare_fixture(fixture)
        before = snapshot(fixture)
        classic, python, fallback = [check_lane(root, fixture, image, platform, lane)
                                     for lane in ("classic", "python", "fallback")]
        assert classic == python == fallback
        assert snapshot(fixture) == before
    print(json.dumps({"platform": platform, "classic_reference": BASE, "verdicts": python[0],
                      "qualified_relative_and_absolute_precedence": True, "diagnostic_master_links_match": True,
                      "missing_master_path_and_message_match": True, "fortran_compiler_qualifier_omitted": True,
                      "invalid_settings_preserve_classic_diagnostics": True,
                      "failed_helper_discarded_and_fell_back": True, "input_fixture_unchanged": True},
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
