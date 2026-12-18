"""Compare the Perl and Python artifact views in isolated deployment copies."""

from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cti.classic_files import ClassicFiles, File

BASE = "2b9071863eaa4c92ec01fd582dbd4c95cc0cb69d"
PAGES = {"get-build-log.cgi": "file", "get-file.cgi": "file", "get-triage-log-file.cgi": "log"}


def request(script, environment, query, *, stock=False, method="GET"):
    argv = ["perl", script] if stock else [script]
    fields = {"REQUEST_METHOD": method, "QUERY_STRING": query}
    stdin = b""
    if method == "POST":
        stdin = query.encode("ascii")
        fields.update({"CONTENT_TYPE": "application/x-www-form-urlencoded", "CONTENT_LENGTH": str(len(stdin)),
                       "QUERY_STRING": ""})
    process = subprocess.run(argv, input=stdin, env={**environment, **fields}, capture_output=True, check=True, timeout=10)
    return process.stdout.decode().replace("\r\n", "\n").split("\n\n", 1)


def content(page, body):
    log = re.search(r"<pre\b[^>]*>(.*?)</pre>", body, re.I | re.S)[1]
    if page == "get-build-log.cgi":
        log = re.sub(r"^<H4>.*?</H4><HR>", "", log, flags=re.S)
    elif page == "get-triage-log-file.cgi":
        log = re.sub(r"^(?:<code>)?<b>.*?</b>\s*", "", log, flags=re.S)
    return unescape(re.sub(r"</?code>|<a\b[^>]*>|</a>", "", log)).strip()


def main():
    temp_root = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with TemporaryDirectory(prefix="cti-artifact-view-", dir=temp_root) as directory:
        root = Path(directory)
        old = root / "old"
        (old / "www/cgi-bin").mkdir(parents=True)
        (old / "lib").mkdir()
        for name in ("CTI_lib.pm", "CTI_global.env", "TestInfo.pm"):
            shutil.copy2(ROOT / "lib" / name, old / "lib" / name)
        for page in (*PAGES, "get-options-file.cgi"):
            data = subprocess.check_output(["git", "show", f"{BASE}:www/cgi-bin/{page}"], cwd=ROOT)
            (old / "www/cgi-bin" / page).write_bytes(data)

        admitted = root / "results"
        admitted.mkdir()
        log = admitted / "run.log"
        payload = "Adding 19: launch\nCompleted 19: success\nDone\n"
        log.write_text(payload)
        outside = root / "other"
        outside.mkdir()
        sentinel = outside / "sentinel"
        sentinel.write_text("outside result root")
        (admitted / "directory-link").symlink_to(outside, target_is_directory=True)
        (admitted / "symlink.log").symlink_to(sentinel)
        os.link(sentinel, admitted / "hardlink.log")
        os.mkfifo(admitted / "fifo.log")
        plus = admitted / "previous+run.log"
        plus.write_text(payload)
        spaced = admitted / "new run.log"
        spaced.write_text("<script>log & text</script>\n")
        huge = admitted / "huge.log"
        with huge.open("wb") as stream:
            stream.truncate(8 * 1024 * 1024 + 1)
        env = {**os.environ, "CTI_HOME": str(ROOT), "DTM_HOME": "",
               "CTI_LEGACY_ARTIFACT_ROOTS": str(admitted), "SCRIPT_NAME": "/cgi-bin/get-file.cgi",
               "SERVER_NAME": "localhost", "SERVER_PORT": "80"}
        for page, key in PAGES.items():
            query = f"{key}={log}"
            _, before = request(old / "www/cgi-bin" / page, env, query, stock=True)
            if page in ("get-triage-log-file.cgi", "get-build-log.cgi"):
                schedules = SimpleNamespace(schedules={"demo": {"rows": []}})
                (admitted / "docVarGdbTest.err").write_bytes(log.read_bytes())
                files = ClassicFiles([str(admitted)], schedules, SimpleNamespace(paths={}), [f"demo={log}"],
                                     [f"demo=unit={admitted}"])
                item = File("triage", str(log)) if page.startswith("get-triage") else File("harness", "", unit="unit")
                route = "/v1/classic-files/demo/" + item.key
                after = files.resolve(route, "lines=all").read()
                assert after["preview"]["head"].strip() == content(page, before) == payload.strip()
                assert after["metadata"]["size"] == log.stat().st_size
                assert files.resolve(route + "/download", "").read().data == log.read_bytes()
                continue
            headers, after = request(ROOT / "www/cgi-bin" / page, env, query)
            assert "Status:" not in headers and "Cache-Control: no-store" in headers
            assert content(page, before) == content(page, after) == payload.strip(), (page, before, after)

        page = "get-file.cgi"
        old_page, new_page = old / "www/cgi-bin" / page, ROOT / "www/cgi-bin" / page
        query = urlencode({"file": str(log), "fi": "19:", "last": "1", "refresh": "45"})
        _, before = request(old_page, env, query, stock=True)
        _, after = request(new_page, env, query)
        assert content(page, before) == content(page, after) == "Completed 19: success"
        assert 'name="end"' in before and 'id="end"' in after
        assert "45" in after and "fi=+19%3A" in after
        _, custom = request(new_page, env, "customize=1")
        assert "List of customizable options" in custom
        _, posted = request(new_page, env, urlencode({"file": str(spaced)}), method="POST")
        assert "&lt;script&gt;log &amp; text&lt;/script&gt;" in posted
        _, previous = request(new_page, env, f"file={plus}")
        assert content(page, previous) == payload.strip()
        for path in (sentinel, admitted / "../other/sentinel", admitted / "directory-link/sentinel",
                     admitted / "hardlink.log", admitted / "symlink.log", admitted / "fifo.log"):
            headers, body = request(new_page, env, urlencode({"file": str(path)}))
            assert "403 Forbidden" in headers and "outside result root" not in body
        headers, _ = request(new_page, {**env, "CTI_LEGACY_ARTIFACT_ROOTS": ""}, f"file={log}")
        assert "403 Forbidden" in headers
        headers, _ = request(new_page, env, f"file={huge}")
        assert "413 Content Too Large" in headers
        options_dir = admitted / "options"
        options_dir.mkdir()
        primary = admitted / "run.opt"
        primary.write_text(f'export OPT_DIR="{options_dir}"\n. $OPT_DIR/first.opt\nexport FINAL=1\n')
        first, second = options_dir / "first.opt", options_dir / "second.opt"
        first.write_text(f". {second}\nexport FIRST=1\n")
        second.write_text("export SECOND=2\n")
        old_opt = old / "www/cgi-bin/get-options-file.cgi"
        new_opt = ROOT / "www/cgi-bin/get-options-file.cgi"
        _, legacy_html = request(old_opt, env, f"file={primary}", stock=True)
        _, modern_html = request(new_opt, env, urlencode({"file": str(primary)}))
        for line in ("export FIRST=1", "export SECOND=2", "export FINAL=1"):
            assert line in legacy_html and line in modern_html
        assert modern_html.index("export SECOND=2") < modern_html.index("export FIRST=1") < modern_html.index("export FINAL=1")

        ignored = root / "must-not-exist"
        first.write_text(f'. "second.opt"\n. {sentinel}\n. "$(touch {ignored})"\n')
        second.write_text('. "first.opt"\nexport INNER=1\n')
        _, guarded = request(new_opt, env, urlencode({"file": str(primary)}))
        assert "export INNER=1" in guarded and "Include cycle:" in guarded
        assert guarded.count("Include unavailable or requires shell evaluation") == 2
        assert not ignored.exists() and "outside result root" not in guarded
        headers, remote = request(new_opt, env, urlencode({"file": "/view/team/run.opt", "view": "team"}))
        assert "501 Not Implemented" in headers and "local copy" in remote


    print(json.dumps({"perl_baseline": BASE, "matching_views": list(PAGES), "native_triage_parity": True, "native_build_parity": True,
                      "filter_tail_and_event_links": True,
                      "encoded_names_and_legacy_plus_links": True, "artifacts_escaped_and_noncacheable": True,
                      "outside_root_and_special_file_reads_refused": True, "size_limit": True,
                      "nested_local_options_parity": True, "cycles_and_dynamic_includes_handled": True,
                      "remote_options_require_local_artifact": True}, indent=2))


if __name__ == "__main__":
    main()
