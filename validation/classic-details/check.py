"""Compare Classic per-test details with React against disposable artifact copies."""

from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.classic_details import case_id, export_cases
from cti.serve import make_server
from cti.store import Store

REFERENCE = runpy.run_path(str(ROOT / "validation/dashboard-metadata/check.py"))
BASE = "4199310688e7fc528523c3edcf875d8c7f99e2d3"
SITE = "https://classic.example.test/CTI"
CAPTURE = "1" * 64
PREFIX = "Regression/Reference/"


def fixture(root, env, epoch):
    (root / "FixtureClock.pm").write_text(REFERENCE["CLOCK"])
    site, _, _ = REFERENCE["deployment"](root)
    page = "www/cgi-bin/chk_test_errors.cgi"
    (site / page).write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{page}"], cwd=ROOT))
    exporter = site / "tools/export-classic-schedule"
    exporter.parent.mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule.pl", exporter)
    cases = REFERENCE["fixtures"](root, epoch)
    work = cases / "alpha/fri/work"
    unit = work / "Regression/Reference"
    app = unit / "D.c"
    app.mkdir(parents=True)
    source = cases / "source"
    source.mkdir()
    options = source / "reference.opt"
    options.write_text("export SELECTIONS=Regression/Reference\n")
    (source / "B.c").write_text("#error preserved compile failure\n")
    (source / "B.expected").write_text("expected output\n")
    (work / "TMEnv").write_text('export EXT_TO_FE="c:cc f:ftn"\n')
    (unit / "B.c").symlink_to(source / "B.c")
    (unit / "B.out.master").symlink_to(source / "B.expected")
    (unit / "B.diagnostic.master").symlink_to(source / "not-present")
    (unit / "B.env").write_text('export ERROR_MASTER_SUFFIX="diagnostic"\nexport OUTPUT_MASTER_SUFFIX="trace"\n')
    (unit / "B.compile.sh").write_text("#!/bin/sh\n# hostinfo: fixture-worker\nprintf 'compiler command'\n")
    (unit / "B.run.sh").write_text("#!/bin/sh\nprintf 'run command'\n")
    (unit / "B.compare.sh").write_text("#!/bin/sh\nprintf 'compare command'\n")
    (unit / "B.diagnostic").write_text("literal <script>Never execute</script>\n")
    (unit / "B.trace").write_text("actual test output\n")
    (unit / "B.out.diff").write_text("< actual\n> expected\n")
    (unit / "B.compile.log").write_text("".join(f"line {i:04d}\n" for i in range(1200)))
    (unit / "B.result").write_text("CompileErr\n")
    (unit / "B.remote_run").write_bytes(b"\0\x01saved binary\n")
    (unit / "B.core").write_bytes(b"\0core placeholder\n")
    (app / "D.iter_1.compile.sh").write_text("#!/bin/sh\n# hostinfo: fixture-application-worker\n")
    (app / "D.out").write_text("application actual\n")
    (app / "compare.results").write_text("comparison details\n")
    (app / "nested").mkdir()
    (app / "nested/core").write_bytes(b"\0core placeholder\n")
    log = cases / "alpha/fri/summary.log"
    log.write_text(log.read_text().replace(str(cases / "reference.opt"), str(options)))
    os.utime(log, (epoch, epoch))
    for name in ("B.c", "D.c"):
        output = REFERENCE["request"](site, env, "chk_test_errors.cgi", {"log": str(log), "arg": PREFIX + name, "details": 1000})
        (root / (name + ".html")).write_text(output)

    # Extra input outside the allowed work/source roots is never published.
    secret = root / "not-approved.txt"
    secret.write_text("Do not capture this fixture\n")
    (unit / "B.unsafe.log").symlink_to(secret)
    with (unit / "B.large.log").open("wb") as big:
        big.truncate(16 * 1024 * 1024 + 1)
    schedule = cases / "reference.sched"
    exported, failures = root / "schedule.json", root / "failures.json"
    exported.write_text(REFERENCE["execute"](site, env, str(exporter), str(schedule)))
    failures.write_text(REFERENCE["execute"](site, env, str(exporter), "--editable-failures", str(schedule)))
    return exported, failures, log, work, source, unit


def main():
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="opencti-classic-details-") as directory:
        root = Path(directory).resolve()
        env = {**os.environ, "CTI_HOME": str(root / "site"), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
               "CT": "/usr/bin/true", "CAT": "/bin/cat", "CTI_SHELL": "/bin/sh", "REPOSITORY_TYPE": "SVN"}
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            env.setdefault("CTI_CHROME_PATH", chrome)
        assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium executable"
        exported, failures, log, work, source, unit = fixture(root, env, epoch)
        saved_log = log.read_bytes()
        digest = sha256(saved_log).hexdigest()
        test_b, test_d = PREFIX + "B.c", PREFIX + "D.c"
        identifier, app_id = (case_id(str(log), digest, test) for test in (test_b, test_d))
        archive = root / "archive"
        evidence = {file: file.read_bytes() for base in (work, source) for file in base.rglob("*")
                    if file.is_file() and not file.is_symlink() and file.name != "B.large.log"}
        proof = subprocess.check_output([
            sys.executable, "-B", "-m", "cti.classic_details", "--schedule", str(exported), "--failures", str(failures),
            "--output", str(archive), "--work-root", str(work), "--source-root", str(source), "--day", "fri",
            "--test", test_b, "--test", test_d,
        ], cwd=ROOT, text=True)
        # The copied Phase 0 fixture also has these same tests in a separate beta bucket.
        assert json.loads(proof) == {"captured": 4, "already_captured": 0, "stale_or_missing": 0}, proof
        assert saved_log == log.read_bytes() and all(file.read_bytes() == raw for file, raw in evidence.items())
        original = (archive / "cases" / (identifier + ".json")).read_bytes()
        modified = unit / "B.trace"
        modified.write_text("later workspace output\n")
        repeated = export_cases(exported, failures, archive, (work,), (source,), ("fri",), (test_b, test_d))
        assert repeated["already_captured"] == 4 and not repeated["captured"]
        assert (archive / "cases" / (identifier + ".json")).read_bytes() == original
        modified.write_bytes(evidence[modified])
        links = root / "links.json"
        links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [
            {"id": CAPTURE, "log": str(log), "test": test_b, "dashboard_url": SITE, "log_sha256": digest}
        ]}))
        store = Store.create(root / "state")
        server = make_server(0, store.root, legacy_url=SITE, classic_schedules=(f"demo={exported}",),
                             classic_failures=(f"demo={failures}",), classic_failure_links=links,
                             classic_details=(f"demo={archive}",), enable_classic_annotations=True)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with patch("cti.classic_failures.time", return_value=epoch):
                result = subprocess.run(
                    ["node", str(HERE / "browser.cjs"), f"http://127.0.0.1:{server.server_address[1]}",
                     str(root), SITE, str(log), str(work), str(source), identifier, app_id, CAPTURE],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=75,
                )
            assert result.returncode == 0, result.stdout + result.stderr
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        print(json.dumps({"classic_baseline": BASE, **json.loads(result.stdout),
                          "capture_left_originals_intact": True, "repeat_capture_kept_original_bundle": True}, indent=2))


if __name__ == "__main__":
    main()
