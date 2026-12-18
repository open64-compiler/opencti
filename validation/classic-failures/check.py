"""Compare Classic failure filters and link identities in disposable deployments."""

import json
import os
from hashlib import sha256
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

from cti.serve import make_server
from cti.store import Store

REFERENCE = runpy.run_path(str(ROOT / "validation/dashboard-metadata/check.py"))
BASE = "13810e44cfa11195165d002eb1ac2631376c76d3"
SITE = "https://classic.example.test/CTI"
REGISTERED = "1" * 64
CASE = "Regression/Reference/B.c"
DEFAULTS = {"old_log": 1, "known_failures": 1}
VIEWS = {
    "default": {},
    "include_code": {"filterin": "CF"},
    "exclude_known": {"filterout": "KF"},
    "exclude_code": {"filterout": "CF"},
    "include_keyword": {"bucketin": "shared"},
    "exclude_view": {"bucketout": "beta", "bucketsort": "view"},
    "code_order": {"sortresby": "ODF,CF"},
    "alphabetical": {"sortresby": "ALPHABETIC"},
    "limited": {"limit": 1},
    "known_only": {"only_known_failures": 1},
    "full_known": {"full_known_failures": 1},
    "without_reruns": {"show_rerun": 0},
    "suppress": {"filterin": "absent", "suppress_no_fails": 1},
}


def fixture(root, epoch, env):
    (root / "FixtureClock.pm").write_text(REFERENCE["CLOCK"])
    site, _, _ = REFERENCE["deployment"](root)
    page = "www/cgi-bin/show-failures.cgi"
    (site / page).write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{page}"], cwd=ROOT))
    exporter = site / "tools/export-classic-schedule"
    exporter.parent.mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule.pl", exporter)
    cases = REFERENCE["fixtures"](root, epoch)
    schedule = cases / "reference.sched"
    schedule.write_text(schedule.read_text().replace('VIEW=>"alpha",', 'VIEW=>"alpha",KEYWORDS=>"shared,nightly",'))
    work = cases / "alpha/fri/work"
    work.mkdir()
    (work / "rerun.demo.log").write_text("disposable rerun log\n")
    log = cases / "alpha/fri/summary.log"
    known = cases / "cache/errors.known_failures.cache"
    known.write_text(known.read_text().replace("'COMMENTS' =>", "'ERR_COMM' =>"))
    for name, opts in VIEWS.items():
        # The old CGI can rewrite caches during a GET. Give every oracle the same starting copy.
        backup = root / "daily-backup"
        cache = cases / "cache"
        if backup.exists():
            shutil.rmtree(cache)
            shutil.copytree(backup, cache)
        else:
            shutil.copytree(cache, backup)
        html = REFERENCE["request"](site, env, "show-failures.cgi", {"sched": str(schedule), **DEFAULTS, **opts})
        (root / f"{name}.html").write_text(html)
    shutil.rmtree(cases / "cache")
    shutil.copytree(root / "daily-backup", cases / "cache")

    exported = root / "schedule.json"
    failures = root / "failures.json"
    links = root / "links.json"
    exported.write_text(REFERENCE["execute"](site, env, str(exporter), str(schedule)))
    failures.write_text(REFERENCE["execute"](site, env, str(exporter), "--failures", str(schedule)))
    links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [
        {"id": REGISTERED, "label": "Fixture capture", "log": str(log), "test": CASE,
         "dashboard_url": SITE + "/", "log_sha256": sha256(log.read_bytes()).hexdigest()},
        {"id": "2" * 64, "label": "Stale capture", "log": str(log), "test": "Regression/Reference/C.c",
         "dashboard_url": SITE + "/", "log_sha256": "0" * 64},
    ]}))
    # The Python request path has access only to inert exports and the pinned logs.
    schedule.unlink()
    shutil.rmtree(cases / "cache")
    return exported, failures, links, log


def main():
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    with TemporaryDirectory(prefix="opencti-classic-failures-") as directory:
        root = Path(directory).resolve()
        env = {**os.environ, "CTI_HOME": str(root / "site"), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
               "PERL_HASH_SEED": "0", "PERL_PERTURB_KEYS": "0"}
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            env.setdefault("CTI_CHROME_PATH", chrome)
        assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium executable"
        exported, failures, links, log = fixture(root, epoch, env)
        store = Store.create(root / "state")
        previous_tz = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        try:
            server = make_server(0, store.root, legacy_url=SITE, classic_schedules=(f"reference={exported}",),
                                 classic_failures=(f"reference={failures}",), classic_failure_links=links)
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                with patch("cti.classic_failures.time", return_value=epoch):
                    result = subprocess.run(
                        ["node", str(HERE / "browser.cjs"), f"http://127.0.0.1:{server.server_address[1]}",
                         SITE, str(root), str(log), REGISTERED, json.dumps(VIEWS)], cwd=ROOT, env=env,
                        capture_output=True, text=True, timeout=80,
                    )
                assert result.returncode == 0, result.stdout + result.stderr
                print(json.dumps({"perl_baseline": BASE, **json.loads(result.stdout)}, indent=2))
            finally:
                server.shutdown()
                thread.join()
                server.server_close()
        finally:
            if previous_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = previous_tz
            time.tzset()


if __name__ == "__main__":
    main()
