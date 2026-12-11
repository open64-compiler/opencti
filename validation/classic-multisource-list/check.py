"""Compare Classic .list discovery with the Python-first reader."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
CLASSIC = "cffc628"
MODULES = ("Scripts/drivers/lib/readListFile.pm", "Scripts/drivers/lib/invokeScript.pm")
HELPER = "Scripts/drivers/lib/read_list_file.py"
GRAMMAR = (b"# discard.c\n\n lead.c second.c\tignored.c last.c\r\n"
           b"  # indented.c\ninline.c # word.c\nnonutf.\xff")
TOKENS = (b"lead.c", b"second.c", b"last.c", b"#", b"indented.c",
          b"inline.c", b"#", b"word.c", b"nonutf.\xff")

INSPECT = """for fixture in grammar empty; do
    /usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MreadListFile -e '
        print map { unpack("H*", $_), "\\n" } readListFile($ARGV[0]);
    ' "/fixtures/$fixture.list" > "/results/$fixture.hex"
done
status=0
/usr/bin/perl -I/opt/cti/Scripts/drivers/lib -MreadListFile -e '
    readListFile($ARGV[0]);
' /fixtures/missing.list > /results/missing.stdout 2> /results/missing.stderr || status=$?
printf '%s\\n' "$status" > /results/missing.status
"""


def prepare_fixture(fixture):
    group = fixture / "groups/Regression"
    unit = group / "ListCheck"
    (unit / "Src").mkdir(parents=True)
    (unit / "Masters").mkdir()
    (group / "tmconfig").write_text(
        "UNIT_DRIVER=regression.pl\nMASTER_FILE_PATH=../Masters\n"
        "RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\nOUTPUT_COMPARE=true\n"
    )
    (unit / "Src/pair.list").write_bytes(b"# comment.c\r\n first.c\tignored.c second.c\r\n")
    (unit / "Src/first.c").write_text(
        '#include <stdio.h>\nconst char *message(void);\n'
        'int main(void) { puts(message()); return 0; }\n'
    )
    (unit / "Src/second.c").write_text('const char *message(void) { return "linked"; }\n')
    (unit / "Src/standalone.c").write_text('#include <stdio.h>\nint main(void) { puts("solo"); return 0; }\n')
    (unit / "Masters/pair.out").write_text("linked\n")
    (unit / "Masters/standalone.out").write_text("solo\n")
    (fixture / "grammar.list").write_bytes(GRAMMAR)
    (fixture / "empty.list").touch()

    options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    (fixture / "run.opt").write_text("\n".join(
        'export SELECTIONS="Regression/ListCheck"' if row.startswith("export SELECTIONS=") else row
        for row in options.splitlines()
    ) + "\n")
    (fixture / "bin").mkdir()
    shim = fixture / "bin/python3"
    shim.write_text(
        '#!/bin/sh\n'
        'if [ "${2##*/}" = read_list_file.py ]; then\n'
        '  printf "%s\\n" "${3##*/}" >> /results/list-reader\n'
        '  if [ "$FIXTURE_REJECT_LIST_READER" = 1 ]; then\n'
        '    printf "incomplete.c\\n"\n'
        '    exit 7\n'
        '  fi\n'
        'fi\n'
        'exec /usr/bin/python3 "$@"\n'
    )
    shim.chmod(0o755)


def mount(source, target, *, readonly=True):
    return ["--mount", f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")]


def check_lane(root, fixture, image, platform, lane):
    overlay = root / (lane + "-modules")
    output = root / (lane + "-results")
    overlay.mkdir()
    output.mkdir()
    command = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
               "--tmpfs", "/tmp:rw,exec,nosuid", "--workdir", "/results", "--cap-drop", "ALL",
               "--platform", platform, *mount(fixture, "/fixtures"), *mount(output, "/results", readonly=False)]
    for filename in MODULES:
        saved = overlay / Path(filename).name
        if lane == "classic":
            content = subprocess.check_output(["git", "show", f"{CLASSIC}:{filename}"], cwd=ROOT)
        else:
            content = (ROOT / filename).read_bytes()
        saved.write_bytes(content)
        command.extend(mount(saved, "/opt/cti/" + filename))
    command.extend(mount(ROOT / HELPER, "/opt/cti/" + HELPER))
    result = subprocess.run([
        *command, "--env", "FIXTURE_REJECT_LIST_READER=" + ("1" if lane == "fallback" else "0"),
        image, "/bin/bash", "-ec", "mkdir -p /tmp/dTM; export PATH=/fixtures/bin:$PATH\n"
        "/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f /fixtures/run.opt "
        "-w /results/work -l /results/summary.log run\n" + INSPECT,
    ], capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, (lane, result.stdout, result.stderr)
    reader = output / "list-reader"
    if lane == "classic":
        assert not reader.exists()
    else:
        calls = Counter(reader.read_text().splitlines())
        assert set(calls) == {"pair.list", "grammar.list", "empty.list", "missing.list"}, calls
    verdicts = {path.name: path.read_text().strip()
                for path in (output / "work/Regression/ListCheck").glob("*.result")}
    assert verdicts == {"pair.result": "SuccessExec", "standalone.result": "SuccessExec"}, (
        lane, verdicts, (output / "summary.log").read_text(), result.stderr,
    )
    tokens = tuple(bytes.fromhex(line) for line in (output / "grammar.hex").read_text().splitlines())
    assert tokens == TOKENS, (lane, tokens)
    assert (output / "empty.hex").read_bytes() == b""
    assert (output / "missing.stdout").read_bytes() == b""
    assert (output / "missing.status").read_text() == "17\n"
    diagnostic = (output / "missing.stderr").read_text()
    assert "can't open list file /fixtures/missing.list" in diagnostic, diagnostic
    return verdicts, tokens, diagnostic


def snapshot(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    with TemporaryDirectory(prefix="opencti-classic-lists-") as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture"
        prepare_fixture(fixture)
        before = snapshot(fixture)
        classic, python, fallback = [
            check_lane(root, fixture, image, platform, lane) for lane in ("classic", "python", "fallback")
        ]
        assert classic == python == fallback
        assert snapshot(fixture) == before
    print(json.dumps({"platform": platform, "classic_reference": CLASSIC,
                      "verdicts": python[0], "component_tests_excluded": True,
                      "classic_token_grammar_matched": True, "empty_list_matched": True,
                      "missing_file_diagnostic_and_exit_matched": True,
                      "failed_helper_discarded_and_fell_back": True, "input_fixture_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
