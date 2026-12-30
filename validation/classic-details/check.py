"""Native dashboard fixtures for the Classic cutover checks."""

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
SITE = "https://classic.example.test/CTI"
CAPTURE = "1" * 64
PREFIX = "Regression/Reference/"


def fixture(root, env, epoch):
    site = REFERENCE["deployment"](root)
    exporter = site / "tools/export-classic-schedule"
    exporter.parent.mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule", exporter)
    shutil.copytree(ROOT / "www/cgi-bin", site / "www/cgi-bin", dirs_exist_ok=True)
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
    exported.write_text(REFERENCE["python_entry"](site, env, str(exporter), str(schedule)))
    failures.write_text(REFERENCE["python_entry"](site, env, str(exporter), "--editable-failures", str(schedule)))
    return exported, failures, log, work, source, unit
