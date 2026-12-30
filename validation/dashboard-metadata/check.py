"""Build deterministic fixtures for the Python CGI endpoints."""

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
REFERENCE = ROOT / "validation/phase0/reference/evidence/reference-001/worker"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PAGES = ("show-schedule.cgi", "show-failures.cgi", "update_known_failures.cgi", "update_all_known_failures.cgi")
REGISTRY = "conf/TestResultTypes.conf"


def deployment(root):
    location = root / "site"
    for name in (REGISTRY, "lib/CTI_global.env", "lib/cti_dashboard_metadata.py", *(f"www/cgi-bin/{page}" for page in PAGES)):
        path = location / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, path)
    (location / "bin/www").mkdir(parents=True)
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
    return location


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
    if post and "revision" not in params:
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
    result = python_entry(deploy, cgi_env, str(tool), post=data if post else "")
    if post:
        assert result.startswith("Status: 302") and "Location:" in result, result
    else:
        assert "content-type: text/html" in result.lower(), result
    assert not any(message in result for message in ("Software error", "Can't access the provided",
                                                     "couldn't parse", "Dashboard metadata helper failed")), result
    return result


class EditorFields(HTMLParser):
    """Extract escaped form fields from the recorded HTML."""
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
