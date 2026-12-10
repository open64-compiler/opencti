"""Compare the Classic TM.pl -s timing sorter with its Python replacement."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
CLASSIC = "60f17fa"
FILES = ("bin/TM.pl", "Scripts/sortUnitList.pm", "Scripts/tmUtilities.pl",
         "Scripts/tmUtilities.py", "Scripts/drivers/lib/invokeScript.pm")
SELECTIONS = ("fast", "unknown_first", "slow", "odd", "high", "unknown_last", "even", "fast")
TIMES = {"fast": (7,), "slow": (130, 120, 200), "odd": (13, 95),
         "high": (10001, 14000, 15000), "even": (10, 60, 110)}
EXPECTED_ORDER = ("high", "unknown_last", "unknown_first", "slow", "even", "odd", "fast")


def prepare_fixture(fixture):
    group = fixture / "groups/Regression"
    group.mkdir(parents=True)
    (group / "tmconfig").write_text(
        "UNIT_DRIVER=regression.pl\nMASTER_FILE_PATH=../Masters\n"
        "RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\nOUTPUT_COMPARE=true\n"
    )
    for name in sorted(set(SELECTIONS)):
        unit = group / name
        (unit / "Src").mkdir(parents=True)
        (unit / "Masters").mkdir()
        (unit / "Src/pass.c").write_text('#include <stdio.h>\nint main(void) { return puts("pass") < 0; }\n')
        (unit / "Masters/pass.out").write_text("pass\n")
    original = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text()
    selected = 'export SELECTIONS="' + " ".join("Regression/" + name for name in SELECTIONS) + '"'
    (fixture / "run.opt").write_text("\n".join(
        selected if row.startswith("export SELECTIONS=") else row for row in original.splitlines()
    ) + "\n")

    logs = fixture / "logs"
    logs.mkdir()
    lines = [f"Task Completed(1, 2, 3, {seconds}) 4:5:Regression/{name} on node\n"
             for name, seconds_list in TIMES.items() for seconds in seconds_list]
    lines += ["Task Completed(1, 2, 3, 99000) 4:5:Regression/unknown_first on node trailing\n",
              "Task Completed(1, 2, 3, invalid) 4:5:Regression/unknown_last on node\n",
              "Task Completed(1, 2, 3, 99999) 4:5:Regression/unselected on node\n"]
    (logs / "server.log").write_text("".join(lines))

    (fixture / "bin").mkdir()
    executable = fixture / "bin/python3"
    executable.write_text(
        '#!/bin/sh\n'
        'if [ "$3" = sort-units ]; then\n'
        '  printf "sort-units\\n" >> /results/timing-reader\n'
        '  if [ "$FIXTURE_REJECT_SORTER" = 1 ]; then exit 2; fi\n'
        'fi\n'
        'exec /usr/bin/python3 "$@"\n'
    )
    executable.chmod(0o755)


def mount(source, target, *, readonly=True):
    return ["--mount", f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")]


def invoke(root, fixture, image, version, platform):
    overlay, output = root / (version + "-overlay"), root / (version + "-results")
    overlay.mkdir()
    output.mkdir()
    command = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
               "--tmpfs", "/tmp:rw,exec,nosuid", "--workdir", "/results", "--cap-drop", "ALL",
               "--platform", platform,
               *mount(fixture, "/fixtures"), *mount(fixture / "logs", "/opt/cti/dtm/log"),
               *mount(output, "/results", readonly=False)]
    for index, filename in enumerate(FILES):
        path = overlay / str(index)
        if version == "classic":
            path.write_bytes(subprocess.check_output(["git", "show", f"{CLASSIC}:{filename}"], cwd=ROOT))
        else:
            shutil.copyfile(ROOT / filename, path)
        command.extend(mount(path, "/opt/cti/" + filename))
    result = subprocess.run([
        *command, "--env", "FIXTURE_REJECT_SORTER=" + ("1" if version == "fallback" else "0"),
        image, "/bin/bash", "-ec",
        "mkdir -p /tmp/dTM; export PATH=/fixtures/bin:$PATH; "
        "/usr/bin/perl /opt/cti/bin/TM.pl -s -nod -nomail -f /fixtures/run.opt "
        "-w /results/work -l /results/summary.log run",
    ], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, (version, result.stdout, result.stderr)
    reader = output / "timing-reader"
    if version == "classic":
        assert not reader.exists()
    else:
        assert reader.read_text() == "sort-units\n"
    work = output / "work"
    ordered = tuple(line.split()[1].removeprefix("Regression/") for line in (work / "TMUnits").read_text().splitlines())
    verdicts = {str(path.relative_to(work)): path.read_text().strip()
                for path in (work / "Regression").rglob("*.result")}
    assert len(verdicts) == len(ordered) == len(set(SELECTIONS)), (ordered, verdicts, result.stdout, result.stderr)
    assert set(ordered) == set(SELECTIONS), ordered
    assert set(verdicts.values()) == {"SuccessExec"}, verdicts
    return ordered, verdicts


def comparable(order):
    """Classic Perl hash order has no contract when units have equal scores."""
    return [name if not name.startswith("unknown_") else "unknown" for name in order]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    with TemporaryDirectory(prefix="opencti-classic-sort-") as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture"
        prepare_fixture(fixture)
        log = fixture / "logs/server.log"
        original_digest = hashlib.sha256(log.read_bytes()).hexdigest()
        classic, wanted = invoke(root, fixture, image, "classic", platform)
        python, verdicts = invoke(root, fixture, image, "python", platform)
        fallback, fallback_verdicts = invoke(root, fixture, image, "fallback", platform)
        assert comparable(classic) == comparable(python) == comparable(fallback), (classic, python, fallback)
        assert python == EXPECTED_ORDER, python
        assert verdicts == wanted == fallback_verdicts
        assert hashlib.sha256(log.read_bytes()).hexdigest() == original_digest
        no_history = subprocess.check_output([
            sys.executable, "-B", str(ROOT / "Scripts/tmUtilities.py"), "sort-units",
            str(root / "missing.log"), "second", "first", "second",
        ])
        assert no_history == b"second\nfirst"
    print(json.dumps({"platform": platform, "classic_reference": CLASSIC, "tm_flag": "-s",
                      "python_order": python, "historical_score_order_matches": True,
                      "selected_unique_units": len(python), "passing_verdicts": len(verdicts),
                      "fallback_matches_classic": True, "missing_history_preserves_selection_order": True,
                      "input_log_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
