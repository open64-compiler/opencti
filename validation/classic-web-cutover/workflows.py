"""Follow the five P2 bookmarks and remove the copied CGI files before exercising React."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from readers import ROOT, HERE, REFERENCE, TOOLS, CASE, ORIGIN, TERMINAL, Links
from cti.api import APIError
from cti.classic_refresh import refresh
from cti.serve import make_server
from cti.store import Store

PAGES = ("show-schedule", "show-failures", "update_cache", "update_known_failures", "update_all_known_failures")
REPORT = "/v1/classic-failures/demo"


def exercise(root):
    epoch = json.loads((TOOLS["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    site, cases = root / "site", root / "cases"
    env = {"PATH": os.environ["PATH"], "CTI_HOME": str(site), "DTM_HOME": "", "TZ": "UTC",
           "FIXTURE_EPOCH": str(epoch), "CT": "/usr/bin/true", "CAT": "/bin/cat",
           "CTI_SHELL": "/bin/sh", "REPOSITORY_TYPE": "SVN", "PYTHONDONTWRITEBYTECODE": "1"}
    schedule, seed, log, work, source, unit = REFERENCE["fixture"](root, env, epoch)
    scripts = site / "www/cgi-bin"
    for page in PAGES:
        shutil.copy2(ROOT / "www/cgi-bin" / (page + ".cgi"), scripts)
    snapshot, index, catalog = root / "snapshot.json", root / "navigation.json", root / "links.json"
    refresh(schedule, seed, snapshot, (cases,))
    data = json.loads(snapshot.read_bytes())
    schedule_path = data["schedule"]
    first = data["buckets"][0]
    assert first["view"] == "alpha"
    catalog.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [{
        "id": REFERENCE["CAPTURE"], "log": str(log), "test": CASE, "dashboard_url": ORIGIN,
        "log_sha256": sha256(log.read_bytes()).hexdigest()}]}))
    state = Store.create(root / "store").root
    config = dict(classic_schedules=[f"demo={schedule}"], classic_failures=[f"demo={snapshot}"],
                  classic_artifact_roots=[str(cases)], legacy_url=ORIGIN,
                  classic_failure_links=catalog, classic_link_origin=ORIGIN)
    with make_server(0, state, **config) as readonly:
        assert readonly.resolver(REPORT + "/refresh", "", None) is None
        view = readonly.resolver(REPORT, "old_log=1", None).read()
        assert "refresh_revision" not in view and "update_cache.cgi" in view["columns"][0]["refresh"]
    for names in (["missing"], ["demo", "demo"]):
        try:
            make_server(0, state, classic_refresh=names, **config).server_close()
        except ValueError:
            continue
        raise AssertionError("Invalid refresh registration accepted")
    with make_server(0, state, classic_refresh=["demo"], **config) as private:
        view = private.resolver(REPORT, "old_log=1&known_failures=1", None).read()
        assert not any(page + ".cgi" in json.dumps(view) for page in PAGES)
    config.update(classic_refresh=["demo"], enable_classic_annotations=True)
    server = make_server(0, state, **config)
    base = "http://127.0.0.1:" + str(server.server_address[1])
    export = [sys.executable, "-B", "-m", "cti.classic_navigation", "--base", base,
              "--classic-schedule", f"demo={schedule}", "--classic-failures", f"demo={snapshot}",
              "--classic-artifact-root", str(cases)]
    index.write_bytes(subprocess.check_output(export, cwd=ROOT))
    env["OPENCTI_NAVIGATION_FILE"] = str(index)
    query = {"sched": schedule_path, "old_log": "OK"}
    for page, target in zip(PAGES, ("classic-failures", "classic-schedule")):
        body = TOOLS["request"](site, env, page + ".cgi", query)
        assert f"{base}/{target}?schedule=demo&old_log=1" in Links(body).hrefs
    # Freeze the inputs after the compatibility report's normal cache maintenance.
    original = {p: p.read_bytes() for p in [schedule, snapshot, log, *cases.glob("cache/*.cache")]}
    index.write_bytes(subprocess.check_output([*export, "--cutover-state", state], cwd=ROOT))
    assert str(root) not in index.read_text()

    def call(page, fields, post=False):
        tool = scripts / (page + ".cgi")
        handler = TOOLS["execute" if page.startswith("show-") else "python_entry"]
        encoded = urlencode(fields)
        cgi = dict(env, REQUEST_METHOD="POST" if post else "GET", QUERY_STRING="" if post else encoded,
                   CONTENT_LENGTH=str(len(encoded)), CONTENT_TYPE="application/x-www-form-urlencoded",
                   SERVER_NAME="localhost", SERVER_PORT="80", SCRIPT_NAME=f"/cgi-bin/{page}.cgi",
                   GATEWAY_INTERFACE="CGI/1.1")
        return handler(site, cgi, str(tool), post=encoded if post else "")

    def redirected(page, **fields):
        response = call(page, {"sched": schedule_path, **fields})
        assert response.startswith("Status: 303"), response[:300]
        url, = [row.split(": ", 1)[1] for row in response.splitlines() if row.startswith("Location:")]
        assert url.startswith(base + "/") and str(root) not in url and ".cgi" not in url
        if fields.get("ascii"):
            assert urlsplit(url).path == REPORT
        else:
            assert parse_qs(urlsplit(url).query)["schedule"] == ["demo"]
        return url

    day, cache = "fri", cases / "cache"
    selector = dict(opt=first["options"], view=first["view"], day=day, log=log, cache_dir=cache)
    bookmarks = {
        "matrix": redirected(PAGES[0], old_log="OK", time_taken=1),
        "report": redirected(PAGES[1], filterin="CF", bucketin="alpha", old_log="OK", known_failures=1),
        "refresh": redirected(PAGES[2], day=day, file=cache / "errors.fri.cache", old_log="OK"),
        "edit": redirected(PAGES[3], **selector, filterin="CF"),
        "bulk": redirected(PAGES[4], day=day, file=cache / "errors.known_failures.cache"),
        "import": redirected(PAGES[1], import_known_failures=1),
        "ascii": redirected(PAGES[1], ascii=1, only_known_failures=1)}
    plus = redirected(PAGES[1], bucketin="C++ / one&two")
    assert parse_qs(urlsplit(plus).query)["bucketin"] == ["C++ / one&two"]
    alias = root / "former.sched"
    alias.symlink_to(schedule_path)
    for target in (schedule_path, alias):
        for page in PAGES[2:]:
            assert call(page, {"sched": target, "day": day}, post=True).startswith("Status: 409")
        assert call(PAGES[1], {"to_schedule": target}, post=True).startswith("Status: 409")
    assert call(PAGES[3], {"sched": schedule_path, **selector, "log": "/missing"}).startswith("Status: 409")
    for page in PAGES:
        (scripts / (page + ".cgi")).unlink()
    # The worker finishes an independent rerun after the snapshot was exported.
    rerun = work / "rerun.p2.log"
    rerun.write_text("Independent P2 rerun\n")
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        chrome = os.environ.get("CTI_CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        with patch("cti.classic_failures.time", return_value=epoch), patch("cti.classic_schedules.time", return_value=epoch), \
             patch("cti.classic_refresh.time", return_value=epoch):
            browser = subprocess.run(["node", HERE / "workflows.cjs", json.dumps(bookmarks), TERMINAL],
                                     cwd=ROOT, env={**os.environ, "CTI_CHROME_PATH": chrome},
                                     text=True, capture_output=True, timeout=100)
            assert browser.returncode == 0, browser.stdout + browser.stderr
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    with make_server(0, state, **config) as restored:
        def report():
            return restored.resolver(REPORT, "old_log=1&show_rerun=1", None).read()

        view = report()
        assert "rerun.p2.log" in json.dumps(view)
        bucket, = parse_qs(urlsplit(bookmarks["edit"]).query)["bucket"]
        editor = restored.resolver("/v1/classic-annotations/demo", urlencode({"bucket": bucket, "day": day}), None).read()
        assert any(item["comment"] == "Review after refresh" for item in editor["known"])
        action = restored.resolver(REPORT + "/refresh", "", None)
        body = {"day": day, "force": True, "revision": view["refresh_revision"]}
        saved, = (state / "classic-refresh").glob("*.json")
        before = saved.read_bytes()
        assert saved.stat().st_mode & 0o777 == 0o600
        assert json.loads(before)["buckets"][0]["cells"]["thu"] == first["cells"]["thu"]

        def blocked():
            try:
                action.write(body)
            except APIError as exc:
                assert exc.status in (409, 503)
            else:
                raise AssertionError("Unexpected snapshot publication")
            assert saved.read_bytes() == before

        held = log.with_name("held.log")
        log.rename(held)
        blocked()
        log.symlink_to(held)
        blocked()
        log.unlink()
        log.write_bytes(b"")
        blocked()
        log.write_bytes(b"# TOTAL TESTS=5, PASS=2, FAIL=3\n")
        blocked()
        log.write_bytes(b"# TOTAL TESTS=5, PASS=2, FAIL=")
        blocked()
        held.rename(log)
        with patch("cti.classic_refresh.atomic_write", side_effect=OSError("storage full")):
            blocked()
        assert action.write(body)["logs_with_evidence"] == 2
        # A new operator publication supersedes the private view immediately.
        snapshot.write_text(json.dumps({**data, "hide_known": not data["hide_known"]}))
        assert "rerun.p2.log" not in json.dumps(report())
        snapshot.write_bytes(original[snapshot])
        assert "rerun.p2.log" in json.dumps(report())
    assert all(path.read_bytes() == contents for path, contents in original.items())
    return {"bookmarks": list(PAGES), "five_handlers_absent_during_browser_test": True,
            "cross_page_filters_and_terminal": True, "editor_bulk_import_and_ascii": True,
            "stale_forms_blocked": True, "refresh_post_auth_scope_revision": True,
            "weekday_age_guard_and_force": True, "restart_and_operator_republication": True,
            "edits_survive_refresh_and_restart": True, "daily_cache_matches_report": True,
            "private_refresh_disables_shared_writes": True,
            "missing_linked_incomplete_and_storage_failure_preserve_snapshot": True,
            "seed_cache_summary_and_other_weekdays_unchanged": True}


if __name__ == "__main__":
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="classic-p2-") as folder:
        print(json.dumps(exercise(Path(folder).resolve()), indent=2))
