"""Exercise Classic TM campaign paths in a disposable configured worker."""

import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
import time

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, regression_setup


def fixture_file(path, text, *, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(0o755)
    return path


def run_with_options(root, home, options, work, log, *args):
    return subprocess.run(
        ["/usr/bin/perl", home / "bin/TM.pl", "-nod", "-nomail", "-f", options,
         "-w", work, "-l", log, *args, "run"],
        cwd=root, env={**os.environ, "CTI_HOME": str(home), "HOME": str(root / "home")},
        capture_output=True, text=True, timeout=30,
    )


def rerun(root, home):
    regression_setup(root, ["first"])
    name = "saved[1]"
    fixture_file(root / name / "previous", "old workspace\n")
    fixture_file(root / f"{name}.clean/previous", "old cleanup directory\n")
    fixture_file(root / f"{name}.tm.log", "old campaign log\n")
    neighbors = {
        root / "saved1/earlier": "neighboring workspace\n",
        root / "saved1.clean/earlier": "neighboring backup\n",
        root / "saved1.tm.log": "neighboring log\n",
    }
    for path, text in neighbors.items():
        fixture_file(path, text)

    saved, log = run_driver(root, home, REGRESSION, name)
    assert verdict(saved, REGRESSION, "first") == "SuccessExec", log
    assert not (saved / "previous").exists()
    assert not (root / f"{name}.clean").exists()
    assert "old campaign log" not in (root / f"{name}.tm.log").read_text()
    assert {path: path.read_text() for path in neighbors} == neighbors
    deadline = time.monotonic() + 5
    while list(root.glob(".cti-tm-clean.*")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not list(root.glob(".cti-tm-clean.*"))

    campaign_evidence = "previous campaign evidence\n"
    log_evidence = "protected data at an invalid log destination\n"
    marker = fixture_file(saved / "previous-campaign", campaign_evidence)
    original = (saved / REGRESSION / "first.result").read_bytes()
    for log_directory in (root / "directory-log", root / f"{name}.clean"):
        previous_log = fixture_file(log_directory / "earlier", log_evidence)
        blocked = run_with_options(root, home, root / f"{name}.opt", saved, log_directory)
        assert blocked.returncode != 0 and "Cannot use a directory as campaign log" in blocked.stderr, blocked
        assert marker.read_text() == campaign_evidence
        assert previous_log.read_text() == log_evidence
        assert (saved / REGRESSION / "first.result").read_bytes() == original
        assert not list(root.glob(".cti-tm-clean.*"))
    return "rejected both log directories before cleanup, preserving the previous campaign and its .clean sibling"


def dispatch(root, home):
    original = regression_setup(root, ["first"])
    unit = f"{REGRESSION}[1]"
    original.rename(root / "groups" / unit)
    # TM generates the first log from the work root before launching the
    # unit. Seed a matching relative path there during the disk preflight.
    probe = fixture_file(
        root / "seed-dispatch-neighbor",
        f'#!/bin/sh\nmkdir -p "$1/{REGRESSION}1"\n'
        f'printf "earlier unit\\n" > "$1/{REGRESSION}1/earlier"\n'
        "printf 'fixture 10000 0 10000 0%% /\\n'\n",
        executable=True,
    )
    saved, log = run_driver(
        root, home, unit, "saved", overrides={"MIN_WORKDIR_SPACE": "1", "CTI_DF": str(probe)},
    )
    assert (saved / "TMmsgs/enumfile.1").read_text() == f"{unit}/first.c\n", log
    assert (saved / "TMmsgs/result.1").read_text() == f"{unit}/first.c SuccessExec\n", log
    assert verdict(saved, unit, "first") == "SuccessExec"
    assert (saved / f"{REGRESSION}1/earlier").read_text() == "earlier unit\n"
    assert not (saved / f"{REGRESSION}1/first.result").exists()
    return "passed the exact bracketed unit to the meta-driver after enumeration"


def disk_space(root, home):
    regression_setup(root, ["first"])
    name = "saved[1]"
    (root / "saved1").mkdir()
    expected = root / name
    probe = fixture_file(
        root / "space-probe",
        '#!/bin/sh\n'
        f'test "$#" -eq 1 && test "$1" = {shlex.quote(str(expected))} || exit 23\n'
        "printf 'fixture 10000 0 10000 0%% /\\n\\n'\n",
        executable=True,
    )
    saved, log = run_driver(
        root, home, REGRESSION, name, overrides={"MIN_WORKDIR_SPACE": "1", "CTI_DF": str(probe)},
    )
    assert verdict(saved, REGRESSION, "first") == "SuccessExec", log

    failed_probe = fixture_file(
        root / "failed-probe", "#!/bin/sh\nprintf 'fixture 10000 0 10000 0%% /\\n'\nexit 19\n",
        executable=True,
    )
    rejected = root / "rejected"
    result = run_with_options(
        root, home, root / f"{name}.opt", rejected, root / "rejected.log", "-x", f"CTI_DF={failed_probe}",
    )
    assert result.returncode != 0 and "command failed" in result.stderr, result
    assert not (rejected / "TMmsgs/enumfile.1").exists()
    return "probed the literal work root and stopped before enumeration when df failed with numeric output"


def post_process(root, home):
    regression_setup(root, ["first"])
    expected = root / "saved"
    first = fixture_file(
        root / "hooks/first[1]",
        f'#!/bin/sh\ntest "$(pwd -P)" = {shlex.quote(str(expected))} || exit 43\n'
        "printf 'first\\n' >> hook-order\n",
        executable=True,
    )
    fixture_file(root / "hooks/first1", "#!/bin/sh\nprintf 'wrong\\n' >> hook-order\n", executable=True)
    middle = fixture_file(
        root / "hooks/prepare report", "#!/bin/sh\nprintf 'middle\\n' >> hook-order\nexit 7\n", executable=True,
    )
    last = fixture_file(root / "hooks/finish", "#!/bin/sh\nprintf 'last\\n' >> hook-order\n", executable=True)
    relative = os.path.relpath(last, home / "Scripts/utils")
    hooks = shlex.join([str(first), str(middle), relative])
    saved, log = run_driver(root, home, REGRESSION, "saved", overrides={"POST_PROCESS_CMD": hooks})
    assert verdict(saved, REGRESSION, "first") == "SuccessExec", log
    assert (saved / "hook-order").read_text() == "first\nmiddle\nlast\n", log
    assert f"{middle} failed with status 7" in log, log
    return "ran quoted literal hook paths in order and reported exit 7 while keeping the test verdict"


def completion(root, home):
    regression_setup(root, ["first"])
    siblings = {
        root / "saved1/TMmsgs/result.1": "neighboring results\n",
        root / "saved1/log.header": "neighboring header\n",
    }
    for path, text in siblings.items():
        fixture_file(path, text)
    saved, log = run_driver(root, home, REGRESSION, "saved[1]", overrides={"DTM_SAVE_MSGS_DIR": "false"})
    assert verdict(saved, REGRESSION, "first") == "SuccessExec", log
    assert not (saved / "TMmsgs").exists() and not (saved / "log.header").exists()
    assert {path: path.read_text() for path in siblings} == siblings
    # Seed an old message in the selected work directory during preflight
    # while the matching neighboring root already holds its own messages.
    marker = fixture_file(
        root / "prepare-messages",
        '#!/bin/sh\nmkdir -p "$1/TMmsgs"\n'
        'printf "stale owned message\\n" > "$1/TMmsgs/stale"\n'
        "printf 'fixture 10000 0 10000 0%% /\\n'\n",
        executable=True,
    )
    kept, log = run_driver(
        root, home, REGRESSION, "saved[1]", overrides={"MIN_WORKDIR_SPACE": "1", "CTI_DF": str(marker)},
    )
    assert not (kept / "TMmsgs/stale").exists()
    assert (kept / "TMmsgs/result.1").read_text() == f"{REGRESSION}/first.c SuccessExec\n", log
    assert (kept / "log.header").is_file()
    assert {path: path.read_text() for path in siblings} == siblings
    return "prepared and removed only the selected messages and honored their retention setting"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    home = parser.parse_args().classic_home
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-tm-campaign-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            **{check.__name__: check(root / check.__name__, home)
               for check in (rerun, dispatch, disk_space, post_process, completion)},
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
