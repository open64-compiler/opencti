"""Exercise Classic case results, live summaries, and copied campaign reports."""

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def perl(home, cwd, code, arguments=(), **environment):
    return subprocess.run(
        ["/usr/bin/perl", "-I", home / "Scripts/drivers/lib", "-e", code, *arguments],
        cwd=cwd,
        env={**os.environ, "CTI_HOME": str(home), "LC_ALL": "C", **environment},
        capture_output=True,
        text=True,
        timeout=20,
    )


def seed(root, units):
    records = root / "TMmsgs"
    records.mkdir(parents=True)
    put(root / "TMUnits", "".join(f"{i}  {unit}\n" for i, (unit, _) in enumerate(units, 1)))
    put(root / "log.header", "# Classic saved summary\n# END OF HEADER\n")
    put(root / "TMEnv",
        f'export TEST_WORK_DIR="{root}"\nexport LOG="{root / "recorded.log"}"\n'
        'export CTI_REPORT_PASSES="true"\nexport CTI_START_TIME="1"\n')
    for i, (_, cases) in enumerate(units, 1):
        put(records / f"enumfile.{i}", "\n".join(cases) + "\n")
    return records


def render(home, work, code, *, total, units=1, output=None, use_files=False):
    return perl(
        home, work, "use recordTestResult; " + code,
        TEST_WORK_DIR=str(work), LOG=str(output or work / "summary.log"),
        CTI_TOTAL_UNITS=str(units), CTI_TOTAL_TESTS=str(total),
        CTI_USE_RESULT_FILE="true" if use_files else "false",
        CTI_REPORT_PASSES="true", CTI_START_TIME="1",
    )


def regenerate(home, work):
    return subprocess.run(
        ["/usr/bin/perl", home / "bin/genTestLog", "-w", work],
        cwd=work.parent,
        env={**os.environ, "CTI_HOME": str(home), "LC_ALL": "C"},
        capture_output=True, text=True, timeout=20,
    )


def case_reader(root, home):
    first = put(root / "first.result", "UnrecognizedVerdict\n")
    put(root / "second.result", "SuccessExec\n")
    messages = root / "result.1"
    result = perl(home, root, '''
use recordTestResult;
readAndRecordTestResult("Regression/Fixture/first.c", "first");
readAndRecordTestResult("Regression/Fixture/second.c", "second");
''', CTI_MSGS_FILE=str(messages))
    assert result.returncode == 0, result
    assert messages.read_text() == (
        "Regression/Fixture/first.c DriverInternalError\nRegression/Fixture/second.c SuccessExec\n"
    )
    assert "invalid or empty saved result" in result.stderr
    assert first.read_text() == "UnrecognizedVerdict\n"
    return "kept an invalid verdict local to its case and preserved the raw result file"


def live_reconciliation(root, home):
    records = seed(root, [("Fixture", ["Fixture/pass", "Fixture/invalid", "Fixture/missing"])])
    worker_result = "Fixture/pass SuccessExec\nFixture/invalid UnknownWorkerTag\n"
    raw = put(records / "result.1", worker_result)
    result = render(home, root, 'processUnitResult("1:Fixture", 1, 0);', total=3)
    assert result.returncode == 0, result
    log = (root / "summary.log").read_text()
    assert "PASS=1,  FAIL=2,  RUNNING=0" in log, log
    assert "DRIVER SCRIPT ERRORS" in log and "Fixture/invalid\n" in log
    assert "MISSING TEST FAILURES" in log and "Fixture/missing\n" in log
    assert raw.read_text() == worker_result
    return "reported a valid pass, a malformed worker verdict, and a missing case separately"


def file_backed(root, home):
    work = root / "campaign[1]"
    records = seed(work, [("Fixture", ["Fixture/selected", "Fixture/later"])])
    neighbor = seed(root / "campaign1", [("Neighbor", ["Neighbor/untouched"])])
    put(neighbor / "result.1", "Neighbor/untouched ExecErr\n")
    put(records / "result.1", "Fixture/selected SuccessExec\n")
    warnings = put(records / "result.1.Warnings", "worker warning sidecar\n")
    put(records / "result.1.Errors", "worker error sidecar\n")
    put(records / "result.9", "Ghost/unused ExecErr\n")
    result = render(home, work, """
use File::Copy qw(copy);
generateLog(1);
copy("$ENV{LOG}", "$ENV{TEST_WORK_DIR}/partial.log") or die $!;
processUnitResult("1:Fixture", 1, 0);
""", total=2, use_files=True)
    assert result.returncode == 0, result
    partial = (work / "partial.log").read_text()
    assert "PASS=1,  FAIL=0,  RUNNING=1" in partial and "Fixture/selected\n" in partial, partial
    log = (work / "summary.log").read_text()
    assert "PASS=1,  FAIL=1,  RUNNING=0" in log and "Fixture/later\n" in log, log
    assert "Neighbor/untouched" not in log and "Ghost/unused" not in log
    assert warnings.read_text() == "worker warning sidecar\n"
    assert (neighbor / "result.1").read_text() == "Neighbor/untouched ExecErr\n"
    return "read only numeric results for the selected work root and ignored sidecars and unenumerated results"


def cancellation(root, home):
    records = seed(root, [("Fixture", ["Fixture/first", "Fixture/second"])])
    marker = put(records / "dtm_cancel.1", "cancelled before any result file\n")
    orphan = put(records / "dtm_cancel.5", "former worker event\n")
    from_messages = render(home, root, "generateLog(0);", total=2, use_files=True)
    assert from_messages.returncode == 0, from_messages
    result = regenerate(home, root)
    assert result.returncode == 0, result
    log = (root / "recorded.log").read_text()
    assert "PASS=0,  FAIL=2,  RUNNING=0" in log and "CANCELLED TESTS" in log, log
    assert log.count("Fixture/first\n") == 1 and log.count("Fixture/second\n") == 1
    assert marker.read_text() == "cancelled before any result file\n"
    assert orphan.read_text() == "former worker event\n"
    return "regenerated a cancellation-only summary from enumeration while preserving both event files"


def standalone(root, home):
    original = root / "original campaign"
    records = seed(original, [("First", ["First/pass", "First/still-running"]), ("Second", ["Second/pending"])])
    put(records / "result.1", "First/pass SuccessExec\n")
    earlier = put(original / "recorded.log", "original summary bytes\n")
    copied = root / "copied campaign [1]"
    shutil.copytree(original, copied)
    result = regenerate(home, copied)
    assert result.returncode == 0, result
    log = (copied / "log").read_text()
    assert "TOTAL TESTS=3,  PASS=1,  FAIL=0,  RUNNING=2" in log, log
    assert "First/pass\n" in log and "2 units running" in log
    assert earlier.read_text() == "original summary bytes\n"
    return "rebuilt partial progress in a copied campaign without overwriting the original log"


def finished_reports(root, home):
    original = root / "original"
    records = seed(original, [
        ("First", ["First/pass", "First/missing"]),
        ("Second", ["Second/no-results"]),
    ])
    worker_result = "First/pass SuccessExec\n"
    raw = put(records / "result.1", worker_result)
    output = original / "recorded.log"
    partial = render(home, original, 'processUnitResult("1:First", 1, 1);',
                     total=3, units=2, output=output, use_files=True)
    assert partial.returncode == 0, partial
    copied_partial = root / "copied partial"
    shutil.copytree(original, copied_partial, ignore=shutil.ignore_patterns("recorded.log"))
    result = regenerate(home, copied_partial)
    assert result.returncode == 0, result
    log = (copied_partial / "log").read_text()
    assert "PASS=1,  FAIL=1,  RUNNING=1" in log, log
    assert "First/missing\n" in log and "Second/no-results\n" not in log, log

    finished = render(home, original, 'processUnitResult("2:Second", 2, 0);',
                      total=3, units=2, output=output, use_files=True)
    assert finished.returncode == 0, finished

    def assert_finished(log):
        assert "PASS=1,  FAIL=2,  RUNNING=0" in log, log
        assert "# End Time was" in log and "MISSING TEST FAILURES" in log, log
        assert "First/missing\n" in log and "Second/no-results\n" in log, log

    assert_finished(output.read_text())
    copied_finished = root / "copied finished"
    shutil.copytree(original, copied_finished, ignore=shutil.ignore_patterns("recorded.log"))
    older = root / "older archived campaign"
    shutil.copytree(original, older, ignore=shutil.ignore_patterns("unit_finished.*"))
    result = regenerate(home, original)
    assert result.returncode == 0, result
    assert_finished(output.read_text())
    assert raw.read_text() == worker_result
    shutil.rmtree(original)
    for copy in (copied_finished, older):
        result = regenerate(home, copy)
        assert result.returncode == 0, result
        assert_finished((copy / "log").read_text())
        assert (copy / "TMmsgs/result.1").read_text() == worker_result
        assert not (copy / "TMmsgs/result.2").exists()
    return "preserved Missing after a unit finished, including a worker with no result and an older final report"


def campaign_membership(root, home):
    records = seed(root, [("First", ["First/pass"]), ("Second", ["Second/pass"])])
    put(records / "result.1", "First/pass SuccessExec\n")
    put(records / "result.2", "Second/pass SuccessExec\n")
    extra = put(records / "enumfile.9", "Ghost/stray\n")
    extra_result = put(records / "result.9", "Ghost/stray ExecErr\n")
    put(records / "unit_finished.9", "")

    live = render(home, root, "generateLog(0);", total=2, units=2, use_files=True)
    assert live.returncode == 0, live
    result = regenerate(home, root)
    assert result.returncode == 0, result
    previous = (root / "recorded.log").read_text()
    for log in (previous, (root / "summary.log").read_text()):
        assert "TOTAL TESTS=2,  PASS=2,  FAIL=0,  RUNNING=0" in log, log
        assert "Ghost/stray" not in log and "Second/pass" in log, log

    (records / "enumfile.2").unlink()
    missing = regenerate(home, root)
    assert missing.returncode != 0 and "Missing enumeration for unit 2 (Second)" in missing.stderr, missing
    assert (root / "recorded.log").read_text() == previous

    put(root / "TMUnits", "1  First\n1  Second\n")
    duplicate = regenerate(home, root)
    assert duplicate.returncode != 0 and "Invalid TMUnits entry 2" in duplicate.stderr, duplicate
    assert (root / "recorded.log").read_text() == previous
    assert extra.read_text() == "Ghost/stray\n" and extra_result.read_text() == "Ghost/stray ExecErr\n"
    return "used TMUnits for live and saved results and refused missing enumeration or duplicate IDs before publication"


def hook_reports(root, home):
    records = seed(root, [("Zeta", ["Zeta/test"]), ("Alpha", ["Alpha/test"])])
    put(records / "run.1.Pre", "Zeta old hook\n")
    put(records / "run.2.Pre", "Alpha pre hook\n")
    put(records / "run.2.Post", "Alpha post hook\n")
    put(records / "run.1.Post.bak", "unrelated saved backup\n")
    put(records / "run.7.Post", "unregistered unit report\n")

    result = render(home, root, '''
use File::Copy qw(copy);
generateLog(2);
copy("$ENV{LOG}", "$ENV{TEST_WORK_DIR}/first.log") or die $!;
my $messages = "$ENV{TEST_WORK_DIR}/TMmsgs";
unlink "$messages/run.1.Pre" or die $!;
open(my $updated, ">", "$messages/run.1.Post") or die $!;
print {$updated} "Zeta current hook\\n";
close($updated) or die $!;
generateLog(2);''', total=2, units=2)
    assert result.returncode == 0, result
    before = (root / "first.log").read_text()
    after = (root / "summary.log").read_text()
    assert before.index("Alpha pre hook") < before.index("Alpha post hook") < before.index("Zeta old hook"), before
    assert after.index("Alpha post hook") < after.index("Zeta current hook"), after
    assert "Zeta old hook" not in after
    for log in (before, after):
        assert "unrelated saved backup" not in log and "unregistered unit report" not in log
    return "refreshed hook names at the same file count and kept exact reports in unit and phase order"


def atomic_summary(root, home):
    seed(root, [("Fixture", ["Fixture/one"])])
    earlier = put(root / "summary.log", "prior summary must survive\n")
    earlier.chmod(0o640)
    (root / "log.header").unlink()
    failed = render(home, root, "generateLog(1);", total=1)
    assert failed.returncode != 0 and "log.header" in failed.stderr, failed
    assert earlier.read_text() == "prior summary must survive\n"
    assert stat.S_IMODE(earlier.stat().st_mode) == 0o640

    put(root / "log.header", "# New header\n")
    ready = render(home, root, "generateLog(1);", total=1)
    assert ready.returncode == 0, ready
    assert earlier.read_text().startswith("# New header\n")
    assert stat.S_IMODE(earlier.stat().st_mode) == 0o640
    target = put(root / "linked target", "prior evidence outside publication\n")
    link = root / "linked log"
    link.symlink_to(target)
    ready = render(home, root, "generateLog(1);", total=1, output=link)
    assert ready.returncode == 0, ready
    assert not link.is_symlink() and link.read_text().startswith("# New header\n")
    assert target.read_text() == "prior evidence outside publication\n"
    assert not list(root.glob(".cti-summary.*"))
    return "kept the old log on failed publication and preserved the target of a linked summary"


CHECKS = (
    case_reader, live_reconciliation, file_backed, cancellation, standalone,
    finished_reports, campaign_membership, hook_reports, atomic_summary,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    home = parser.parse_args().classic_home
    with TemporaryDirectory(prefix="opencti-result-reporting-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            **{check.__name__: check(root / check.__name__, home) for check in CHECKS},
        }
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
