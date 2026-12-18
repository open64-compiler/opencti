"""Compare a React Classic schedule with stock CGI output in isolated copies."""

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

from cti.classic_schedules import snapshot
from cti.serve import make_server
from cti.store import Store

REFERENCE = runpy.run_path(str(ROOT / "validation/dashboard-metadata/check.py"))
BASE = "0f2b2e7b3f455b56d36ef2391f29203b1265b6bd"
SITE = "https://classic.example.test/CTI"
VIEWS = {
    "dated": {"show_version": 1, "time_taken": 1, "show_setup": 1},
    "older": {"old_log": 1, "show_setup": 0, "show_version": 1, "time_taken": 1, "actions": 0, "cellcolor": 0},
}


def fixture(root, epoch):
    (root / "FixtureClock.pm").write_text(REFERENCE["CLOCK"])
    site, _, _ = REFERENCE["deployment"](root)
    schedule_page = "www/cgi-bin/show-schedule.cgi"
    (site / schedule_page).write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{schedule_page}"], cwd=ROOT))
    exporter = site / "tools/export-classic-schedule"
    exporter.parent.mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule.pl", exporter)
    cases = REFERENCE["fixtures"](root, epoch)
    schedule = cases / "reference.sched"
    contents = schedule.read_text().replace('VIEW=>"alpha",', 'VIEW=>"alpha",ACTIONS=>"-nomail run",CELLCOLOR=>"#ddeeff",')
    contents = contents.replace("\n1;\n", '\n$SCHED_Menu{"Schedule help"}="https://classic.example.test/help";\n1;\n')
    schedule.write_text(contents)
    for bucket, elapsed in (("alpha", 90), ("beta", 120)):
        log = cases / bucket / "fri/summary.log"
        content = log.read_text()
        if bucket == "beta":
            content = content.replace("TOTAL TESTS=5,  PASS=2,  FAIL=3", "TOTAL TESTS=5,  PASS=5,  FAIL=0")
        log.write_text(content + f"\n# TIME_TAKEN --> 00:{elapsed // 60:02d}:{elapsed % 60:02d} [{epoch} - {epoch - elapsed}]\n")
        os.utime(log, (epoch - 30, epoch - 30))
    stale = cases / "beta/wed/summary.log"
    os.utime(stale, (epoch - 9 * 86400,) * 2)
    return site, cases


def main():
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    with TemporaryDirectory(prefix="opencti-classic-schedule-") as directory:
        root = Path(directory).resolve()
        site, cases = fixture(root, epoch)
        env = {**os.environ, "CTI_HOME": str(site), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
               "PERL_HASH_SEED": "0", "PERL_PERTURB_KEYS": "0"}
        schedule = cases / "reference.sched"
        exported = root / "schedule.json"
        exported.write_text(REFERENCE["execute"](site, env, str(site / "tools/export-classic-schedule"), str(schedule)))
        alternate = root / "second-schedule.json"
        alternate.write_text(json.dumps({**json.loads(exported.read_text()), "title": "Second Classic schedule"}))
        for name, options in VIEWS.items():
            html = REFERENCE["request"](site, env, "show-schedule.cgi", {"sched": str(schedule), **options})
            (root / f"{name}.html").write_text(html)
        # Removing the original schedule confirms the server only consumes its export.
        schedule.unlink()
        store = Store.create(root / "state")
        previous_tz = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        try:
            server = make_server(0, store.root, legacy_url=SITE, classic_schedules=(f"reference={exported}", f"second={alternate}"))
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
                if Path(chrome).is_file():
                    env.setdefault("CTI_CHROME_PATH", chrome)
                assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium executable"
                with patch("cti.classic_schedules.time", return_value=epoch):
                    result = subprocess.run(
                        ["node", str(HERE / "browser.cjs"), f"http://127.0.0.1:{server.server_address[1]}",
                         SITE, str(root), str(cases / "alpha/thu/summary.log")],
                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=70,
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
