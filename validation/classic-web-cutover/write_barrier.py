"""Exercise real Classic forms, report maintenance and imports in a disposable site."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode

from workflows import ROOT, TOOLS, PAGES, Store
from cti.classic_navigation import link_key

FIXTURES = runpy.run_path(str(ROOT / "validation/classic-annotations/check.py"))
MATRIX, REPORT, REFRESH, EDIT, BULK = PAGES


def check(root):
    epoch = json.loads((TOOLS["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    site, env, cases, sched, source, known = FIXTURES["deployment"](root, epoch)
    env.pop("OPENCTI_NAVIGATION_FILE", None)
    env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", CTI_LEGACY_ARTIFACT_ROOTS=str(cases))
    scripts = site / "www/cgi-bin"
    for page in PAGES:
        shutil.copy2(ROOT / f"www/cgi-bin/{page}.cgi", scripts)
    shutil.copy2(ROOT / "bin/www/import_known_failures.py", site / "bin/www")
    daily = cases / "cache/errors.fri.cache"
    log = cases / "alpha/fri/summary.log"
    schedule, snapshot = root / "schedule.json", root / "snapshot.json"
    exporter = str(site / "tools/export-classic-schedule")
    schedule.write_text(TOOLS["execute"](site, env, exporter, str(sched)))
    snapshot.write_text(TOOLS["execute"](site, env, exporter, "--editable-failures", str(sched)))
    state = Store.create(root / "state").root
    (state / "classic-annotations").mkdir(mode=0o700)
    index = root / "index.json"
    args = [sys.executable, "-B", "-m", "cti.classic_navigation", "--base", "http://localhost:8123",
            "--classic-schedule", f"demo={schedule}", "--classic-failures", f"demo={snapshot}",
            "--classic-artifact-root", str(cases)]
    reader = json.loads(subprocess.check_output(args, cwd=ROOT))
    cutover = json.loads(subprocess.check_output([*args, "--cutover-state", state], cwd=ROOT))

    def request(page, fields, post=False):
        body = urlencode(fields)
        cgi = dict(env, REQUEST_METHOD="POST" if post else "GET", QUERY_STRING="" if post else body,
                   CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/x-www-form-urlencoded",
                   SERVER_NAME="localhost", SERVER_PORT="80", SCRIPT_NAME=f"/cgi-bin/{page}.cgi",
                   GATEWAY_INTERFACE="CGI/1.1")
        runner = TOOLS["execute" if page in (MATRIX, REPORT) else "python_entry"]
        return runner(site, cgi, str(scripts / f"{page}.cgi"), post=body if post else "")

    def submission(page, params, **changes):
        hidden = TOOLS["EditorFields"](request(page, params)).hidden
        assert hidden["revision"] and hidden["sched"] == str(sched)
        return {**hidden, **changes}

    edit = submission(EDIT, {"sched": sched, "opt": cases / "reference.opt", "view": "alpha",
                             "day": "fri", "log": log, "cache_dir": known.parent},
                      add="Add", add_opt="rd_add", **{"comm_Regression/Reference/C.c": "pre-cutover"})
    bulk = submission(BULK, {"sched": sched, "file": known, "day": "fri"}, add="Add",
                      day_failures=f"{log},Regression/Reference/D.c", comments="bulk change")
    importer = {"from_schedule": source, "to_schedule": sched}
    refresh = {"sched": sched, "day": "fri", "file": daily, "old_log": "OK"}
    # If these requests fall through, the original form revisions are still valid.
    protected = [(EDIT, edit, True), (BULK, bulk, True), (REPORT, importer, True),
                 (REFRESH, refresh, False), (REPORT, {"sched": sched}, False),
                 (REPORT, {"sched": sched, "cache_dir": known.parent}, False),
                 (MATRIX, {"sched": sched}, False)]

    def evidence():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in [sched, log, source, *known.parent.iterdir()]
                if p.is_file()}

    saved = evidence()
    env["OPENCTI_NAVIGATION_FILE"] = str(index)
    index.write_text(json.dumps(cutover))
    for page, fields, post in protected[:5]:
        response = request(page, fields, post)
        assert response.startswith("Status: 409" if post else "Status: 303"), (page, response[:200])
    assert saved == evidence()

    incomplete = dict(cutover["links"])
    del incomplete[link_key("cutover", sched)]
    defects = {"missing": None, "malformed": "{", "wrong schema": json.dumps({**cutover, "schema": "bogus"}),
               "invalid links": json.dumps({**cutover, "links": []}),
               "missing cutover entry": json.dumps({**cutover, "links": incomplete}),
               "invalid URL": json.dumps({"schema": cutover["schema"], "links": {**incomplete, "a" * 64: "bad"}}),
               "unreadable": None}
    for defect, content in defects.items():
        index.unlink(missing_ok=True)
        if content is not None:
            index.write_text(content)
        if defect == "unreadable":
            if os.geteuid():
                index.write_text(json.dumps(reader))
                index.chmod(0)
            else:
                index.mkdir()
        for page, fields, post in protected:
            response = request(page, fields, post)
            assert response.startswith("Status: 503") and "no-store" in response.lower(), (defect, page, response[:150])
            assert evidence() == saved, (defect, page)
        if index.is_dir():
            index.rmdir()
    index.unlink(missing_ok=True)

    # The same saved forms work when the operator explicitly restores Classic.
    for page, fields in [(EDIT, edit), (BULK, bulk)]:
        index.write_text(json.dumps(reader))
        response = request(page, fields, True)
        assert response.startswith("Status: 302") and known.read_bytes() != saved[known][1], response[:200]
        known.write_bytes(saved[known][1])
    # Older reader-only v1 indexes remain valid for unregistered campaigns.
    reader.pop("links_sha256")
    index.write_text(json.dumps(reader))
    assert request(REFRESH, refresh).startswith("Status: 302")
    assert daily.read_bytes() != saved[daily][1]
    env.pop("OPENCTI_NAVIGATION_FILE")
    assert "Imported 1 annotations" in request(REPORT, importer, True)
    assert b"Imported annotation" in known.read_bytes()
    return {"index_failures": list(defects), "blocked_requests": len(defects) * len(protected),
            "unchanged_site_files": True, "verified_rollback": ["edit", "bulk", "refresh", "import"]}


if __name__ == "__main__":
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="classic-write-barrier-") as folder:
        print(json.dumps(check(Path(folder).resolve()), indent=2))
