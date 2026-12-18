"""Follow actual Classic callers into a loopback React dashboard on copied inputs."""
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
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
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from cti.classic_details import export_cases
from cti.classic_navigation import link_key
from cti.classic_refresh import refresh
from cti.serve import make_server
from cti.store import Store
from lib.cti_artifacts import MAX_BYTES

REFERENCE = runpy.run_path(str(ROOT / "validation/classic-details/check.py"))
TOOLS = REFERENCE["REFERENCE"]
CASE = REFERENCE["PREFIX"] + "B.c"
ORIGIN = REFERENCE["SITE"]
TERMINAL = "opencti-session://failure/" + REFERENCE["CAPTURE"]
PHP = "php:8.3-cli-alpine"
REMOTE = "/scheduler logs/server + 1.log"


class Links(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.hrefs = set()
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.add(dict(attrs).get("href", ""))


def dtm(index, log, options):
    # Load only the real reader functions. The full PHP page connects to a live scheduler.
    source = (ROOT / "dtm/www/cgi-bin/dTMState.php").read_text()
    command = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
               "--cap-drop", "ALL", "-i", "-v", f"{index}:/index:ro", "-e", "OPENCTI_NAVIGATION_FILE=/index",
               PHP, "php"]
    subprocess.run([*command, "-l"], input=source, text=True, capture_output=True, check=True)
    helpers = source[source.index("function ctiReader("):source.index("function timeHHMM(")]
    probe = """<?php
$web_root_cti = 'https://classic.test';
echo json_encode(array(
    ctiReader('log', $argv[1], 'fallback'),
    ctiReader('options', $argv[2], 'fallback'),
    ctiDtmLog($argv[3], 'alice + bob&1'),
    ctiDtmLog($argv[3], null, 50),
    ctiDtmLog('/different/server + 1.log', null, 200)
));
"""
    output = subprocess.check_output([*command, "--", str(log), str(options), REMOTE],
                                     input=probe.replace("<?php", "<?php\n" + helpers), text=True)
    return [unescape(url) for url in json.loads(output)]


def large_summary(page, sched, log, links, entry, cache, detail):
    """Exercise the actual Perl failure list even when the viewer cannot load the log."""
    def report():
        hrefs = page("show-failures", sched=sched, old_log="OK", known_failures=1, cache_dir=cache)
        assert detail in hrefs  # The cached failure is still displayed.
        return TERMINAL in hrefs

    def publish():
        binding = {**entry, "log_sha256": sha256(log.read_bytes()).hexdigest()}
        links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [binding]}))

    failure = f"# Total Number of COMPILATION FAILURES = 1\r\n{CASE}\r\n".encode()
    padding = b"#" + b"x" * (MAX_BYTES - len(failure) - 2) + b"\n"
    for extra in (b"", b"\n"):
        log.write_bytes(padding + extra + failure)
        publish()
        assert report(), f"Missing Terminal at {log.stat().st_size} bytes"
    # Both the failure and the change to its digest occur beyond the viewer limit.
    prefix = b"#" + b"x" * MAX_BYTES + b"\n"
    log.write_bytes(prefix + failure)
    publish()
    assert report()
    with log.open("ab") as stream:
        stream.write(b"# changed\n")
    assert not report()
    publish()
    assert report()
    saved = log.with_suffix(".saved")
    log.rename(saved)
    log.symlink_to(saved)
    assert not report()
    log.unlink()
    os.link(saved, log)
    assert not report()
    log.unlink()
    log.write_bytes(prefix + f"# Total Number of PASSES = 1\n{CASE}\n".encode())
    publish()
    assert not report()
    # A continuation at a read boundary cannot become a failure heading.
    log.write_bytes(prefix[:-1] + b"x" * (64 * 1024 - 1) + failure)
    publish()
    assert not report()


def exercise(root):
    epoch = json.loads((TOOLS["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    env = {"PATH": os.environ["PATH"], "CTI_HOME": str(root / "site"), "DTM_HOME": "", "TZ": "UTC",
           "FIXTURE_EPOCH": str(epoch), "CT": "/usr/bin/true", "CAT": "/bin/cat",
           "CTI_SHELL": "/bin/sh", "REPOSITORY_TYPE": "SVN", "PYTHONDONTWRITEBYTECODE": "1"}
    schedule, seed, log, work, source, unit = REFERENCE["fixture"](root, env, epoch)
    site, cases = root / "site", root / "cases"
    for name in ("cti", "lib", "tools/cti_session", "tools/cti_reservation"):
        for src in (ROOT / name).rglob("*.py"):
            dst = site / src.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    for page in ("addtest", "show-failures", "show-schedule", "get-log-file", "chk_test_errors", "update_known_failures"):
        path = f"www/cgi-bin/{page}.cgi"
        shutil.copy2(ROOT / path, site / path)
    shutil.copy2(ROOT / "conf/TestLevelCustomizableOptions.conf", site / "conf")
    options = cases / "reference.opt"
    log.write_text(log.read_text().replace(str(source / "reference.opt"), str(options)))
    os.utime(log, (epoch, epoch))
    original = log.read_bytes()
    tmout = Path(str(log) + ".tmout")
    tmout.write_text("Classic TM output\n")
    rerun = work / "rerun.caller.log"
    rerun.write_text("registered rerun\n")
    staged = cases / "server.log"
    staged.write_text("unrelated task\nalice + bob&1 exact match\n")
    snapshot, archive = root / "failures-now.json", root / "archive"
    refresh(schedule, seed, snapshot, (cases,))
    export_cases(schedule, snapshot, archive, (work,), (source,), ("fri",), (CASE,))
    links = root / "private.json"
    entry = {"id": REFERENCE["CAPTURE"], "log": str(log), "test": CASE,
             "dashboard_url": ORIGIN, "log_sha256": sha256(original).hexdigest()}
    links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [entry]}))
    state = Store.create(root / "store")
    extra = [f"demo={staged}", f"demo={unit / 'B.compile.log'}"]
    server = make_server(0, state.root, classic_schedules=[f"demo={schedule}"], classic_failures=[f"demo={snapshot}"],
                         classic_details=[f"demo={archive}"], classic_artifact_roots=[str(cases)], classic_files=extra,
                         classic_failure_links=links, classic_link_origin=ORIGIN, legacy_url=ORIGIN)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    index = root / "routes.json"
    export = [sys.executable, "-B", "-m", "cti.classic_navigation", "--base", base, "--git-enrollment",
              "--start-tests", "--classic-schedule",
              f"demo={schedule}", "--classic-failures", f"demo={snapshot}", "--classic-details", f"demo={archive}",
              "--classic-artifact-root", str(cases), "--classic-file", extra[0], "--classic-file", extra[1],
              "--alias", REMOTE + "=" + staged.name]
    index.write_bytes(subprocess.check_output(export, cwd=ROOT))
    assert str(root) not in index.read_text() and TERMINAL not in index.read_text()
    routes = json.loads(index.read_bytes())["links"]

    def url(role, path, test=""):
        return routes[link_key(role, path, test)]

    def page(name, **params):
        body = TOOLS["request"](site, env, name + ".cgi", params)
        assert "cti-sessions.js" not in body and "data-catalog" not in body
        return Links(body).hrefs

    def contains(actual, *expected):
        assert set(expected) <= actual, (set(expected) - actual, sorted(actual)[:5])

    sched = cases / "reference.sched"
    env.update(OPENCTI_NAVIGATION_FILE=str(index), CTI_SESSION_LINKS_FILE=str(links), OPENCTI_LINK_ORIGIN=ORIGIN)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        summary, opt = url("log", log), url("options", options)
        detail, tm = url("case", log, CASE), url("tmout", tmout)
        schedule_link = url("schedule", sched)
        contains(page("show-schedule", sched=sched, old_log="OK"), opt, summary, tm, schedule_link,
                 base + "/classic-start?start=demo")
        report = page("show-failures", sched=sched, old_log="OK", known_failures=1, show_rerun=1)
        contains(report, opt, summary, detail, schedule_link, TERMINAL, url("log", rerun),
                 url("daily-cache", cases / "cache/errors.fri.cache"), url("known-cache", cases / "cache/errors.known_failures.cache"))
        contains(page("addtest"), base + "/registries#options", base + "/test-adoption")
        contains(report, base + "/registries#results")
        contains(page("get-log-file", log=log), opt, tm, detail, TERMINAL)
        expanded = page("get-log-file", log=log, details=20)
        assert any(url.startswith("get-log-file.cgi?") and "details=" not in url for url in expanded)
        contains(page("chk_test_errors", log=log, arg=CASE), summary, opt, TERMINAL, url("file", unit / "B.compile.log"))
        contains(page("update_known_failures", sched=sched, opt=options, view="alpha", day="fri", log=log,
                      cache_dir=cases / "cache"), opt, detail)
        job_log, job_opt, filtered, tail, unknown = dtm(index, log, options)
        assert (job_log, job_opt) == (summary, opt)
        assert filtered.startswith(url("file", staged) + "&find=") and tail == url("file", staged) + "&lines=50"
        assert urlsplit(unknown).hostname == "classic.test"
        chrome = os.environ.get("CTI_CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        env["OPENCTI_LINK_ORIGIN"] = "https://other.invalid"
        assert TERMINAL not in page("get-log-file", log=log)
        env["OPENCTI_LINK_ORIGIN"] = ORIGIN
        valid_catalog = links.read_bytes()
        links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [entry, entry]}))
        assert TERMINAL not in page("get-log-file", log=log)
        links.write_bytes(valid_catalog)
        assert log.read_bytes() == original
        # Pin the original list so that a later changed or passing summary still
        # exercises identity verification for the same visible failure row.
        cache = shutil.copytree(cases / "cache", root / "saved-cache")
        result = subprocess.run(["node", HERE / "readers.cjs", detail, summary, filtered, str(log), TERMINAL],
                                cwd=ROOT, env={**os.environ, "CTI_CHROME_PATH": chrome},
                                text=True, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
        assert TERMINAL not in page("get-log-file", log=log)
        assert TERMINAL not in page("show-failures", sched=sched, old_log="OK")
        large_summary(page, sched, log, links, entry, cache, detail)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    return {"classic_pages": ["show-schedule", "show-failures", "addtest", "get-log-file", "chk_test_errors",
                              "update_known_failures"], "registered_options_tm_summary_rerun_and_caches": True,
            "dtm_php_staged_log_alias_tail_literal_filter_and_unregistered_fallback": True,
            "site_registry_links": True, "classic_action_forms_reachable": True, "duplicate_catalog_rejected": True, "no_browser_catalog": True,
            "react_start_and_git_add_tests": True,
            "active_terminal_binding": True, "wrong_origin_and_reused_slot_denied": True,
            "terminal_at_and_above_8_mib": True, "large_changed_linked_and_passing_logs_denied": True,
            "oversized_line_continuation_ignored": True,
            "saved_bookmark_after_reuse": True}


if __name__ == "__main__":
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="classic-readers-") as folder:
        print(json.dumps(exercise(Path(folder).resolve()), indent=2))
