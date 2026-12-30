"""Native dashboard fixtures for the Classic cutover checks."""

from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.classic_annotations import same_diagnostic
from cti.serve import make_server
from cti.store import Store

REFERENCE = runpy.run_path(str(ROOT / "validation/dashboard-metadata/check.py"))
PREFIX = "Regression/Reference/"


def deployment(root, epoch):
    site = REFERENCE["deployment"](root)
    (site / "tools").mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule", site / "tools/export-classic-schedule")
    env = {**os.environ, "CTI_HOME": str(site), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
           "WEB_SERVER": socket.gethostname()}
    cases = REFERENCE["fixtures"](root, epoch)
    target = cases / "reference.sched"
    schedule = target.read_text().replace('reference.opt",VIEW=>"beta"', 'second.opt",VIEW=>"beta"')
    target.write_text(schedule)
    cache = cases / "cache/errors.known_failures.cache"
    cache.write_text(cache.read_text().replace("'COMMENTS' =>", "'ERR_COMM' =>"))
    (cases / "source-cache").mkdir()
    source = cases / "source.sched"
    source.write_text("\n".join(line for line in schedule.splitlines() if 'VIEW=>"beta"' not in line)
                      .replace(str(cases / "cache"), str(cases / "source-cache"))
                      .replace("/alpha/", "/source-alpha/").replace("measured synthetic reference", "import source"))
    source_cache = cases / "source-cache/errors.known_failures.cache"
    source_cache.write_text(cache.read_text().replace("/alpha/", "/source-alpha/")
                            .replace("Phase 0 synthetic known-failure annotation", "Imported annotation"))
    return site, env, cases, target, source, cache
