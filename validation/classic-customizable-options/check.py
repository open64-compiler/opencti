"""Compare the historical Classic option registry with its Python-first reader."""

import argparse
from collections import Counter
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = "55e3f8e"
MODULES = ("Scripts/drivers/lib/readTestLevelCustomizableOptions.pm", "Scripts/drivers/lib/invokeScript.pm")
HELPER = "Scripts/drivers/lib/read_customizable_options.py"
REGISTRY = "conf/TestLevelCustomizableOptions.conf"
UNIT = "Regression/RegistryCheck"
SHARED = runpy.run_path(str(ROOT / "validation/classic-multisource-list/check.py"))
mount = SHARED["mount"]
snapshot = SHARED["snapshot"]
EDGE_KEYS = (b"", b" EXPLICIT ", b"::literal", b"NONUTF\xff", b"NO_DESCRIPTION", b"TrailingText ")
EDGE_DATA = (b"# skip comment\n\n EXPLICIT @description\n::literal@more@text\n"
             b"NO_DESCRIPTION\nNONUTF\xff@opaque bytes\nTrailingText @")

RUN = """mkdir -p /tmp/dTM; export PATH=/fixtures/bin:$PATH
/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f /fixtures/run.opt \\
    -w /results/work -l /results/summary.log run
read_registry() {
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MreadTestLevelCustomizableOptions "$@"
}
CTI_HOME=/fixtures/edge read_registry -e '
    my %first = readTestLevelCustomizableOptions();
    $ENV{CTI_HOME} = "/fixtures/missing";
    my %cached = readTestLevelCustomizableOptions();
    for my $registry (\\%first, \\%cached) {
        print map { unpack("H*", $_), "\\n" } sort keys %$registry;
    }
' > /results/edge.hex
CTI_HOME=/fixtures/empty read_registry -e '
    my %empty = readTestLevelCustomizableOptions();
    exit(scalar keys %empty);
'
for fixture in duplicate missing; do
    status=0
    CTI_HOME="/fixtures/$fixture" read_registry -e 'readTestLevelCustomizableOptions()' \\
        > "/results/$fixture.stdout" 2> "/results/$fixture.stderr" || status=$?
    printf '%s\\n' "$status" > "/results/$fixture.status"
done
"""


def prepare_fixture(fixture):
    unit = fixture / "groups" / UNIT
    (unit / "Src").mkdir(parents=True)
    (unit / "Masters").mkdir()
    (unit.parent / "tmconfig").write_text(
        "UNIT_DRIVER=regression.pl\nMASTER_FILE_PATH=../Masters\n"
        "RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\nOUTPUT_COMPARE=true\n"
    )
    (unit / "Src/check.c").write_text(
        "#include <stdio.h>\n"
        "#if !defined(REGISTRY_CHECK) || REGISTRY_CHECK != 42\n"
        '#error "The test-level compiler option was not applied"\n'
        "#endif\n"
        'int main(void) { puts("configured"); return 0; }\n'
    )
    (unit / "Src/check.tmconfig").write_text('CC_OPTIONS="-DREGISTRY_CHECK=42"\nCTI_FIXTURE_OPTION=recorded\n')
    (unit / "Masters/check.out").write_text("configured\n")
    options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    (fixture / "run.opt").write_text("\n".join(
        f'export SELECTIONS="{UNIT}"' if row.startswith("export SELECTIONS=") else row
        for row in options.splitlines()
    ) + "\n")
    for name, data in {"stock": (ROOT / REGISTRY).read_bytes() + b"CTI_FIXTURE_OPTION@Isolated fixture\n",
                       "edge": EDGE_DATA, "empty": b"# no definitions\n",
                       "duplicate": b"REPEATED@first\nREPEATED@second\n"}.items():
        destination = fixture / name / REGISTRY
        destination.parent.mkdir(parents=True)
        destination.write_bytes(data)
    (fixture / "bin").mkdir()
    shim = fixture / "bin/python3"
    shim.write_text(
        '#!/bin/sh\n'
        'if [ "${2##*/}" = read_customizable_options.py ]; then\n'
        '  printf "%s\\n" "$3" >> /results/registry-reader\n'
        '  if [ "$FIXTURE_REJECT_READER" = 1 ]; then\n'
        '    printf "INCOMPLETE\\n"\n'
        '    exit 7\n'
        '  fi\n'
        'fi\n'
        'exec /usr/bin/python3 "$@"\n'
    )
    shim.chmod(0o755)


def check_lane(root, fixture, image, platform, lane):
    overlay, output = root / (lane + "-modules"), root / (lane + "-results")
    overlay.mkdir()
    output.mkdir()
    command = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
               "--tmpfs", "/tmp:rw,exec,nosuid", "--workdir", "/results", "--cap-drop", "ALL",
               "--platform", platform, *mount(fixture, "/fixtures"), *mount(output, "/results", readonly=False),
               *mount(fixture / "stock" / REGISTRY, "/opt/cti/" + REGISTRY)]
    for filename in MODULES:
        saved = overlay / Path(filename).name
        content = (subprocess.check_output(["git", "show", f"{BASE}:{filename}"], cwd=ROOT)
                   if lane == "classic" else (ROOT / filename).read_bytes())
        saved.write_bytes(content)
        command.extend(mount(saved, "/opt/cti/" + filename))
    command.extend(mount(ROOT / HELPER, "/opt/cti/" + HELPER))
    command += ["--env", "FIXTURE_REJECT_READER=" + ("1" if lane == "fallback" else "0"),
                image, "/bin/bash", "-ec", RUN]
    result = subprocess.run(command, capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, (lane, result.stdout, result.stderr)
    reader = output / "registry-reader"
    if lane == "classic":
        assert not reader.exists()
    else:
        calls = Counter(reader.read_text().splitlines())
        assert calls.pop("/opt/cti/" + REGISTRY) >= 1
        assert calls == Counter({f"/fixtures/{kind}/{REGISTRY}": 1
                                 for kind in ("edge", "empty", "duplicate", "missing")}), calls
    work = output / "work" / UNIT
    verdict = (work / "check.result").read_text().strip()
    assert verdict == "SuccessExec", (lane, verdict, (output / "summary.log").read_text())
    assert b'export CTI_FIXTURE_OPTION="recorded"' in (work / "check.env").read_bytes()
    keys = tuple(bytes.fromhex(line) for line in (output / "edge.hex").read_text().splitlines())
    assert keys == EDGE_KEYS * 2, (lane, keys)
    diagnostics = {}
    for kind, expected in (("duplicate", "duplicate definition of REPEATED"), ("missing", "open failed for")):
        assert (output / f"{kind}.stdout").read_bytes() == b""
        assert (output / f"{kind}.status").read_text() == "17\n"
        diagnostics[kind] = (output / f"{kind}.stderr").read_text()
        assert expected in diagnostics[kind], diagnostics[kind]
    return verdict, keys, diagnostics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    with TemporaryDirectory(prefix="opencti-classic-customizable-options-") as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture"
        prepare_fixture(fixture)
        before = snapshot(fixture)
        classic, python, fallback = [
            check_lane(root, fixture, image, platform, lane) for lane in ("classic", "python", "fallback")
        ]
        assert classic == python == fallback
        assert snapshot(fixture) == before
    print(json.dumps({"platform": platform, "classic_reference": BASE, "verdict": python[0],
                      "per_test_compiler_option_applied": True, "custom_registry_key_preserved_in_environment": True,
                      "literal_keys_and_non_utf8_matched": True, "per_process_registry_cache_matched": True,
                      "empty_registry_matched": True, "duplicate_and_missing_diagnostics_matched": True,
                      "failed_helper_discarded_and_fell_back": True, "input_fixture_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
