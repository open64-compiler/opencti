"""Compare the old Perl metadata helpers and their real callers in scratch copies."""

from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
BASE = "6fa805bfcb28ed3ffd61efd952a4066b803f6857"
REFERENCE = ROOT / "validation/phase0/reference/evidence/reference-001/worker"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PAGES = ("show-schedule.cgi", "show-failures.cgi", "update_known_failures.cgi", "update_all_known_failures.cgi")
REGISTRY = "conf/TestResultTypes.conf"
CLOCK = """
package FixtureClock;
use CGI ();
# The old page called an alias absent from newer CGI.pm.
*CGI::endform = \&CGI::end_form unless CGI->can("endform");
BEGIN {
    *CORE::GLOBAL::time = sub () { 0 + $ENV{FIXTURE_EPOCH} };
    *CORE::GLOBAL::localtime = sub (;$) { CORE::localtime(@_ ? $_[0] : $ENV{FIXTURE_EPOCH}) };
}
1;
"""
METADATA = """
my %codes = CTI_lib::get_failcodes($ARGV[0]);
print encode_json({
    headers => [CTI_lib::get_week_dates()],
    prior => {map { $_ => CTI_lib::get_prevdate($_) } @ARGV[1..$#ARGV]},
    codes => {map {unpack("H*", $_) => unpack("H*", $codes{$_})} keys %codes}
});
"""


def execute(deploy, env, *args, post=""):
    result = subprocess.run(["perl", "-I" + str(deploy / "lib"), "-I" + str(deploy.parent), "-MFixtureClock", *args],
                            cwd=deploy, env=env, input=post, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, (args, result.stdout[-1200:], result.stderr)
    return result.stdout


def deployment(root):
    location = root / "site"
    files = [REGISTRY, "lib/CTI_lib.pm", "lib/TestInfo.pm", "lib/CTI_global.env", "lib/cti_dashboard_metadata.py",
             "bin/www/update_cache.pl", *(f"www/cgi-bin/{page}" for page in PAGES)]
    for name in files:
        path = location / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, path)
    # Use the host Perl for the stock page's existing cache refresh command.
    cache_tool = location / "bin/www/update_cache.pl"
    cache_tool.write_text(cache_tool.read_text().replace("/usr/local/bin/perl", shutil.which("perl"), 1))
    updater = location / "bin/www/update_cache.py"
    updater.write_text(f"""#!{shutil.which('python3')}
import os
from pathlib import Path
import sys
sys.path.insert(0, {str(ROOT)!r})
from lib.classic_exports import cache_main
raise SystemExit(cache_main(Path(__file__).resolve().parents[2], epoch=int(os.environ['FIXTURE_EPOCH'])))
""")
    updater.chmod(0o755)
    new = (location / "lib/CTI_lib.pm").read_bytes()
    old = subprocess.check_output(["git", "show", f"{BASE}:lib/CTI_lib.pm"], cwd=ROOT)
    changed = ("www/cgi-bin/show-schedule.cgi", "www/cgi-bin/show-failures.cgi", "www/cgi-bin/update_known_failures.cgi",
               "www/cgi-bin/update_all_known_failures.cgi")
    previous = {name: subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=ROOT) for name in changed}
    current = {name: (location / name).read_bytes() for name in changed}
    return location, {"lib/CTI_lib.pm": old, **previous}, {"lib/CTI_lib.pm": new, **current}


def fixtures(root, epoch):
    case = root / "cases"
    case.mkdir()
    for path in REFERENCE.rglob("summary.log"):
        target = case / path.relative_to(REFERENCE)
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = path.read_text().replace("/export", str(case)).replace("/fixtures/reference.opt", str(case / "reference.opt"))
        target.write_text(raw)
        offset = ("fri", "thu", "wed").index(path.parent.name)
        ts = epoch - offset * 86400
        os.utime(target, (ts, ts))
    (case / "reference.opt").write_text("export SELECTIONS=Regression/Reference\n")
    (case / "reference.sched").write_text((REFERENCE / "reference.sched").read_text()
                                         .replace("/export", str(case)).replace("/fixtures", str(case)))
    (case / "cache").mkdir()
    for path in (REFERENCE / "cache").glob("*.cache"):
        (case / "cache" / path.name).write_text(path.read_text().replace("/export", str(case)))
    return case


def python_entry(deploy, env, tool, *args, post=""):
    wrapper = """import os, runpy, sys, time
time.time = lambda: int(os.environ['FIXTURE_EPOCH'])
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    result = subprocess.run([sys.executable, "-B", "-c", wrapper, tool, *args],
                            cwd=deploy, env={**env, "PYTHONPATH": str(ROOT),
                                             "CTI_LEGACY_ARTIFACT_ROOTS": str(deploy.parent / "cases")},
                            input=post, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, (tool, result.stdout, result.stderr)
    return result.stdout


def request(deploy, env, page, params, *, post=False):
    tool = deploy / "www/cgi-bin" / page
    runner = python_entry if b"python3" in tool.read_bytes().splitlines()[0] else execute
    if post and runner is python_entry and "revision" not in params:
        # Follow the actual form on each save, including the fresh revision.
        scope = {name: value for name, value in params.items() if name in
                 ("sched", "opt", "view", "day", "file", "cache_dir", "log", "prev_day", "prev_log",
                  "filterin", "filterout", "link_back")}
        form = EditorFields(request(deploy, env, page, scope))
        params = {**params, "revision": form.hidden["revision"]}
    data = urlencode(params, doseq=True)
    cgi_env = {**env, "REQUEST_METHOD": "POST" if post else "GET",
               "QUERY_STRING": "" if post else data, "SERVER_NAME": "localhost", "SERVER_PORT": "80",
               "SCRIPT_NAME": f"/cgi-bin/{page}", "GATEWAY_INTERFACE": "CGI/1.1"}
    if post:
        cgi_env.update({"CONTENT_TYPE": "application/x-www-form-urlencoded", "CONTENT_LENGTH": str(len(data))})
    result = runner(deploy, cgi_env, str(tool), post=data if post else "")
    if post:
        assert result.startswith("Status: 302") and "Location:" in result, result
    else:
        assert "content-type: text/html" in result.lower(), result
    assert not any(message in result for message in ("Software error", "Can't access the provided",
                                                     "couldn't parse", "Dashboard metadata helper failed")), result
    return result


class EditorFields(HTMLParser):
    """Compare submitted cases across the CGI.pm and Python HTML renderers."""
    def __init__(self, page):
        super().__init__()
        self.fields = []
        self.hidden = {}
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        name = fields.get("name", "")
        if tag == "input" and fields.get("type") == "hidden":
            self.hidden[name] = fields.get("value", "")
        if tag == "input" and name.startswith(("comm_", "ck_delete_")):
            self.fields.append(name)
        if tag == "option" and not fields["value"].endswith(",STATUS"):
            self.fields.append(fields["value"])


def exercise(root, deploy, env, epoch):
    case = fixtures(root, epoch)
    schedule = {"sched": str(case / "reference.sched"), "old_log": "OK"}
    options = {**schedule, "opt": str(case / "reference.opt"), "view": "alpha", "day": "fri",
               "log": str(case / "alpha/fri/summary.log"), "cache_dir": str(case / "cache")}
    cache = case / "cache/errors.known_failures.cache"
    pages = {
        "schedule": request(deploy, env, "show-schedule.cgi", schedule),
        "failures": request(deploy, env, "show-failures.cgi", schedule),
        "filtered_failures": request(deploy, env, "show-failures.cgi", {**schedule, "filterin": "CF"}),
        "failure_import_form": request(deploy, env, "show-failures.cgi", {**schedule, "import_known_failures": 1}),
        "known_failures": request(deploy, env, "update_known_failures.cgi", options),
        "bulk_known_failures": request(deploy, env, "update_all_known_failures.cgi",
                                       {**schedule, "day": "fri", "file": str(cache)}),
    }
    # Both rerun and remaster use this shared read-only form renderer.
    render_env = {**env, "REQUEST_METHOD": "GET", "SERVER_NAME": "localhost", "SERVER_PORT": "80",
                  "SCRIPT_NAME": "/cgi-bin/rerun_test.cgi",
                  "QUERY_STRING": urlencode({"log": options["log"], "show": "1"})}
    pages["shared_log_renderer"] = execute(deploy, render_env, "-MCTI_lib", "-MCGI", "-e",
                                           'print CTI_lib::render_log_file(CGI->new, "Rerun", "rerun");')
    assert "ck_CF_Regression/Reference/B.c" in pages["shared_log_renderer"]
    assert "Options file, view" in pages["schedule"]
    assert "Regression/Reference/B.c" in pages["filtered_failures"]
    assert "Regression/Reference/C.c" not in pages["filtered_failures"]
    assert "Regression/Reference/C.c" in pages["known_failures"]
    assert "reference day" in pages["bulk_known_failures"]
    assert "Import known failures" in pages["failure_import_form"]

    page = "update_known_failures.cgi"
    request(deploy, env, page, {**options, "add": "Add", "add_opt": "rd_add", "comm_Regression/Reference/C.c": "local parity"},
            post=True)
    bulk = "update_all_known_failures.cgi"
    request(deploy, env, bulk, {**schedule, "day": "fri", "file": str(cache), "add": "Add",
                               "comments": "bulk parity", "day_failures": f'{case / "alpha/fri/summary.log"},Regression/Reference/D.c'},
            post=True)
    # Read the written cache using the unchanged Perl consumer.
    updated = json.loads(execute(deploy, env, "-MCTI_lib", "-MJSON::PP=encode_json", "-e",
                                 "print encode_json(CTI_lib::retrieve_cache($ARGV[0]));", str(cache)))
    bucket = updated[str(case / "alpha/fri/summary.log")]
    for name, comment in (("C.c", "local parity"), ("D.c", "bulk parity")):
        entry = bucket["Regression/Reference/" + name]
        assert entry["ERR_COMM_DATE"] == "11/13/26" and entry["ERR_COMM"] == comment, entry

    # The cache update CLI is also a confirmed caller of the week helper.
    if "bin/www/update_cache.py" in (deploy / "lib/CTI_lib.pm").read_text():
        refreshed_run = subprocess.run([deploy / "bin/www/update_cache.py", "-day", "fri", "-sched", case / "reference.sched"],
                                       env=env, cwd=deploy, capture_output=True, text=True, timeout=20)
        assert refreshed_run.returncode == 0, refreshed_run.stderr
    else:
        execute(deploy, env, str(deploy / "bin/www/update_cache.pl"), "-day", "fri", "-sched", str(case / "reference.sched"))
    refreshed = json.loads(execute(deploy, env, "-MCTI_lib", "-MJSON::PP=encode_json", "-e",
                                   "print encode_json(CTI_lib::retrieve_cache($ARGV[0]));", str(case / "cache/errors.fri.cache")))
    return pages, updated, refreshed


def main():
    epoch = json.loads((REFERENCE / "clock.json").read_text())["reference_epoch"]
    with TemporaryDirectory(prefix="cti-dashboard-metadata-") as directory:
        root = Path(directory).resolve()
        (root / "FixtureClock.pm").write_text(CLOCK)
        deploy, old, new = deployment(root)
        baseline = root / "extended.conf"
        baseline.write_bytes((deploy / REGISTRY).read_bytes() +
                             b"\nOldTag@  mixed Label  @Old description\nByteTag@\xe9 Test@Test\n")
        environments = [
            ("reference", "UTC", epoch),
            ("calendar_rollover", "UTC", int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())),
            ("dst_forward", "America/Los_Angeles", int(datetime(2026, 3, 9, 7, 30, tzinfo=timezone.utc).timestamp())),
            ("dst_backward", "America/Los_Angeles", int(datetime(2026, 11, 2, 7, 30, tzinfo=timezone.utc).timestamp())),
        ]
        observations = []
        for version in (old, new):
            for name, data in version.items():
                (deploy / name).write_bytes(data)
            metadata = {}
            for name, zone, stamp in environments:
                env = {**os.environ, "CTI_HOME": str(deploy), "DTM_HOME": "", "TZ": zone, "FIXTURE_EPOCH": str(stamp),
                       "PERL_HASH_SEED": "0", "PERL_PERTURB_KEYS": "0"}
                data = json.loads(execute(deploy, env, "-MCTI_lib", "-MJSON::PP=encode_json", "-e",
                                          METADATA, str(baseline), *DAYS))
                metadata[name] = data
            env.update({"TZ": "UTC", "FIXTURE_EPOCH": str(epoch)})
            pages, updates, refresh = exercise(root, deploy, env, epoch)
            observations.append((metadata, pages, updates, refresh))
            shutil.rmtree(root / "cases")
        before, after = observations
        assert before[0] == after[0], (before[0], after[0])
        editors = ("known_failures", "bulk_known_failures")
        for name in before[1]:
            if name in editors:
                expected, actual = (EditorFields(run[1][name]).fields for run in observations)
                assert expected and sorted(expected) == sorted(actual), (name, expected, actual)
                continue
            expected = before[1][name].replace('href="./describe-test-results.cgi"', 'href="/registries#results"')
            assert expected == after[1][name], (name, expected, after[1][name])
        assert before[2:] == after[2:], (before[2:], after[2:])
        rejected = subprocess.run(["perl", "-I" + str(deploy / "lib"), "-MCTI_lib", "-e",
                                   'CTI_lib::get_prevdate("noday")'], env=env, cwd=deploy,
                                  capture_output=True, text=True, timeout=5)
        assert rejected.returncode and "Unknown weekday" in rejected.stderr
    print(json.dumps({"perl_baseline": BASE, "checked_calendars": list(before[0]),
                      "failure_labels": len(before[0]["reference"]["codes"]),
                      "normalized_registry_link": "/registries#results",
                      "otherwise_byte_identical_read_pages": [name for name in before[1] if name not in editors],
                      "editor_test_selections": editors,
                      "single_and_bulk_known_failure_cache_parity": True, "cache_refresh_parity": True,
                      "invalid_weekday_rejected": True,
                      "reference_log_sha256": sha256((REFERENCE / "alpha/fri/summary.log").read_bytes()).hexdigest()},
                     indent=2))


if __name__ == "__main__":
    main()
