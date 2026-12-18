"""Check the native web cutover from the checksummed package in a fresh install."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.classic_links import producer_urls
from cti.classic_navigation import link_key

BUILD = runpy.run_path(str(ROOT / "validation/perl-free/build_release.py"))
SMOKE = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))


def check_release_boundary():
    for name in ("www/cgi-bin/dispatch", "lib/cti_artifact_cgi.py", "server.php", "test.cgi"):
        try:
            BUILD["verify_perl_free_entry"](name, b"")
        except ValueError:
            continue
        raise AssertionError(f"release accepted {name}")


def failure_fixture(logs):
    work = logs / "mon/work"
    unit = work / "Regression/Demo"
    unit.mkdir(parents=True)
    (work / "TMEnv").write_text('export EXT_TO_FE="c:cc"\n')
    source = logs / "demo.c"
    source.write_text("int main(void) {return 1;}\n")
    (unit / source.name).symlink_to(source)
    core = unit / "demo.core"
    core.write_bytes(b"\0synthetic private core")
    (unit / "demo.c.file").symlink_to(core.name)
    (unit / "demo.out.master").symlink_to(core.name)
    (unit / "demo.renamed.log").write_bytes(b"\x7fELF\x02\x01" + bytes(10) + b"\x04\x00renamed")
    (unit / "demo.mach.log").write_bytes(b"\xcf\xfa\xed\xfe" + bytes(8) + b"\x04\x00\x00\x00renamed")
    (unit / "core.123").write_bytes(b"\0unowned core")
    (unit / "demo.run.sh").symlink_to("core.123")
    (unit / "demo.log").write_text("normal log\n")
    log = work.parent / "run.log"
    log.write_text(f"# TEST_WORK_DIR --> {work}\n# OPTIONS_FILE --> {logs / 'test.opt'}\n"
                   f"# OPTIONSFILE2 --> {core}\n# END OF HEADER\n# TOTAL TESTS=1, PASS=0, FAIL=1\n"
                   "# Total Number of EXECUTION FAILURES = 1\nRegression/Demo/demo.c\n")
    rerun = work / "rerun.123.log"
    rerun.write_text(f"# OPTIONS_FILE --> {logs / 'unregistered.opt'}\n# END OF HEADER\nrerun summary\n")
    (logs / "unregistered.opt").write_text("unrelated\n")
    rerun.with_suffix(".opt").write_text("export RERUN=1\n")
    rerun.with_suffix(".out").write_text("Classic rerun output\n")
    return log, rerun, unit


def capture_checks(root, release, env, schedule, failures, unit):
    blocked = {"demo.c.file", "demo.out.master", "demo.core", "demo.run.sh", "demo.renamed.log", "demo.mach.log"}
    original = {path: path.read_bytes() for path in unit.iterdir()}
    for opted in (False, True):
        folder = root / ("opted" if opted else "default")
        command = [sys.executable, "-B", "-m", "cti.classic_details", "--schedule", schedule, "--failures", failures,
                   "--work-root", root / "logs", "--output", folder]
        if opted:
            command.append("--include-cores")
        assert json.loads(SMOKE["call"](command, release, env))["captured"] == 1
        manifest, = (folder / "cases").glob("*.json")
        items = json.loads(manifest.read_bytes())["artifacts"]
        assert {item["name"] for item in items if item["status"] == "core_excluded"} == blocked
        assert {item["name"] for item in items if item["status"] == "saved" and item["role"] != "core"} == {
            "run.log", "test.opt", "demo.c", "demo.log"}
        # Check the object directory too. Hiding the download alone would leak bytes.
        for name in blocked:
            payload = original[unit / name]
            obj = folder / "objects" / sha256(payload).hexdigest()
            if opted and payload == original[unit / "demo.core"]:
                assert obj.read_bytes() == payload
            else:
                assert not obj.exists()
        assert [item["name"] for item in items if item["role"] == "core"] == (["demo.core"] if opted else [])
    assert all(path.read_bytes() == raw for path, raw in original.items())
    return manifest.stem


def check_rerun(port, get, log, rerun, failures):
    def route(href):
        key, = parse_qs(urlsplit(href).query)["file"]
        return "/v1/classic-files/demo/" + key

    def status(path):
        return SMOKE["request"](port, "GET", path)[0]

    generated, = producer_urls("https://site.test", "demo", "log", str(rerun))
    header = route(generated)
    page = json.loads(get(header))["data"]
    assert page["role"] == "rerun" and get(page["download"]) == rerun.read_bytes()
    opt, output = (route(page["links"][key]) for key in ("options", "tmout"))
    assert get(opt + "/download") == rerun.with_suffix(".opt").read_bytes()
    assert get(output + "/download") == rerun.with_suffix(".out").read_bytes()
    # A header cannot register an arbitrary path. Ignore linked companions and
    # recheck file access even for a previously issued download link.
    options = rerun.with_suffix(".opt")
    saved = options.with_suffix(".saved")
    options.rename(saved)
    options.symlink_to(log.parent.parent / "unregistered.opt")
    assert not json.loads(get(header))["data"]["links"]["options"]
    assert status(opt + "/download") == 403
    options.unlink()
    saved.rename(options)
    tmout = Path(str(rerun) + ".tmout")
    tmout.write_text("TM rerun output\n")
    alternate = route(json.loads(get(header))["data"]["links"]["tmout"])
    assert get(alternate + "/download") == tmout.read_bytes()
    # A producer has no parent digest. Never guess between two parents.
    original = failures.read_bytes()
    data = json.loads(original)
    cells = data["buckets"][0]["cells"]
    cells["tue"].update(reruns=[str(rerun)], sha256="1" * 64)
    failures.write_text(json.dumps(data))
    assert status(header) == 409
    assert get(page["download"]) == rerun.read_bytes()
    failures.write_bytes(original)
    log.write_text("# weekday reused\n")
    for path in (header, page["download"], opt, output, alternate):
        assert status(path) == 409, path
        if not path.endswith("/download"):
            assert status(path + "/download") == 409


def exercise(root, archive):
    call, request = SMOKE["call"], SMOKE["request"]
    install = root / "installed"
    restricted = root / "bin"
    restricted.mkdir()
    (restricted / "python3").symlink_to(sys.executable)
    env = {"HOME": str(root), "PATH": str(restricted), "PYTHONNOUSERSITE": "1"}
    digest = sha256(archive.read_bytes()).hexdigest()
    assert archive.with_name(archive.name + ".sha256").read_text().split() == [digest, archive.name]
    call([sys.executable, "-B", ROOT / "tools/setup-opencti", "--install-dir", install,
          "--archive", archive, "--sha256", digest, "--port", "0"], root, env)
    release, = (install / "releases").iterdir()
    assert (release / "lib/cti_artifacts.py").is_file()
    for pattern in ("*.cgi", "*.php", "*_cgi.py", "cgi-bin", "www"):
        assert not list(release.rglob(pattern)), pattern

    logs = root / "logs"
    logs.mkdir()
    triage = logs / "triage + review.log"
    payload = b"first line\ncompiler output <&>\n"
    triage.write_bytes(payload)
    (logs / "docVarGdbTest.err").write_bytes(payload)
    (logs / "report").write_text("Build complete")
    (logs / "test.opt").write_text('source "$CTI_GROUPS/child.opt"')
    (logs / "child.opt").write_text("export LEVEL=2")
    log, rerun, unit = failure_fixture(logs)
    definition, schedule, failures = (root / name for name in ("source.json", "schedule.json", "failures.json"))
    definition.write_text(json.dumps({"schema": "opencti.classic-definition/v1", "rows": [
        {"options": str(logs / "test.opt"), "log": str(logs / "DAY/run.log"), "days": ["mon"]}]}))
    call([sys.executable, "-B", "-m", "cti.classic_refresh", "--definition", definition, "--schedule", schedule,
          "--output", failures, "--artifact-root", logs], release, env)
    identifier = capture_checks(root, release, env, schedule, failures, unit)
    # Generate the same index a site deploys, from the freshly installed package.
    origin = "https://dashboard.test"
    command = [sys.executable, "-B", "-m", "cti.classic_navigation", "--base", origin,
               "--classic-schedule", f"demo={schedule}", "--classic-failures", f"demo={failures}",
               "--classic-details", f"demo={root / 'default'}", "--classic-artifact-root", logs,
               "--classic-file", f"demo={triage}", "--alias", "/worker/server.log=" + triage.name]
    raw = call(command, release, env).decode()
    routes = json.loads(raw)["links"]
    assert str(root) not in raw and "/worker/" not in raw
    assert routes[link_key("registry", "results")] == origin + "/registries#results"
    assert routes[link_key("registry", "options")] == origin + "/registries#options"
    assert routes[link_key("case", log, "Regression/Demo/demo.c")].endswith("case=" + identifier + "&live=1")
    assert routes[link_key("file", "/worker/server.log")] == routes[link_key("file", triage)]
    for bad in ("javascript:alert(1)", "https://user@invalid", "https://site.test?token=secret"):
        invalid = command.copy()
        invalid[invalid.index(origin)] = bad
        assert subprocess.run(invalid, cwd=release, env=env, capture_output=True).returncode != 0
    # Exercise the grouped report beyond the matrix display limit.
    data = json.loads(failures.read_bytes())
    data["buckets"][0]["known"] = [{"test": f"Regression/Demo/{i}.c", "type": "CompileErr", "code": "CF",
                                    "message": "observed", "comment": "shared   diagnostic", "date": ""}
                                   for i in range(1001)]
    failures.write_text(json.dumps(data))
    trace = root / "start.log"
    with trace.open("wb") as output:
        server = subprocess.Popen([install / "start-dashboard", "--classic-schedule", f"demo={schedule}",
                                   "--classic-failures", f"demo={failures}", "--classic-artifact-root", logs,
                                   "--classic-refresh", "demo",
                                   "--classic-details", f"demo={root / 'default'}",
                                   "--classic-build", f"demo=Demo={logs}", "--classic-option-var", f"CTI_GROUPS={logs}",
                                   "--classic-registry-dir", release / "conf", "--classic-link-origin", "https://site.test",
                                   "--classic-file", f"demo={triage}", "--classic-triage-log", f"demo={triage}"],
                                  cwd=root, env=env, stdout=output, stderr=output)
    try:
        for _ in range(200):
            match = re.search(r"listening on http://127\.0\.0\.1:(\d+)", trace.read_text())
            if match:
                port = int(match[1])
                break
            if server.poll() is not None:
                raise AssertionError(trace.read_text())
            time.sleep(.05)
        else:
            raise AssertionError(trace.read_text())

        def get(path):
            status, body = request(port, "GET", path)
            assert status == 200, (path, status, body[:240])
            return body

        assert b'href="/classic-start"' in get("/launch")
        assert b"Start tests" in get("/classic-start")
        assert get("/classic-start.js") and get("/classic-start.css")
        assert request(port, "POST", "/v1/classic-start")[0] == 401
        details = "/v1/classic-details/demo/" + identifier
        items = json.loads(get(details + "?live=1"))["data"]["artifacts"]
        for role, path, expected in (("file", "/worker/server.log", payload), ("log", log, log.read_bytes()),
                                     ("options", logs / "test.opt", (logs / "test.opt").read_bytes()),
                                     ("log", rerun, rerun.read_bytes())):
            key, = parse_qs(urlsplit(routes[link_key(role, path)]).query)["file"]
            assert get("/v1/classic-files/demo/" + key + "/download") == expected
        assert request(port, "GET", details + "/artifacts/0/download?live=1")[0] == 400
        for index, item in enumerate(items):
            if item["status"] == "core_excluded":
                assert item["preview"] is None and item["download"] is None and item["sha256"] is None
                assert request(port, "GET", f"{details}/artifacts/{index}/download")[0] == 404
        props = json.loads(get("/v1/classic-schedules/demo"))["data"]
        assert props["links"]["failures"].startswith("/classic-failures?schedule=demo")
        report = json.loads(get("/v1/classic-failures/demo"))["data"]
        assert report["refresh_revision"] and any(col["can_refresh"] for col in report["columns"])
        pair, = props["builds"]
        for role, expected in (("harness", payload), ("report", b"Build complete")):
            key, = parse_qs(urlsplit(pair[role]).query)["file"]
            assert get(f"/v1/classic-files/demo/{key}/download") == expected
        key, = parse_qs(urlsplit(props["rows"][0]["option_href"]).query)["file"]
        assert b"export LEVEL=2" in get(f"/v1/classic-files/demo/{key}?includes=1")
        assert get("/registries.js") and b"CompileErr" in get("/v1/registries/results")
        link, = props["triage_logs"]
        assert link["label"] == triage.name and str(logs) not in link["href"]
        key, = parse_qs(urlsplit(link["href"]).query)["file"]
        assert get(f"/v1/classic-files/demo/{key}/download") == payload
        assert "1001 CF    shared diagnostic" in get("/v1/classic-failures/demo/groups?ascii=1&limit=1").decode()
        assert "shared diagnostic" not in get("/v1/classic-failures/demo/groups?ascii=1&filterout=CF").decode()
        check_rerun(port, get, log, rerun, failures)
        assert request(port, "GET", details + "?live=1")[0] == 409
        assert json.loads(get(details))["data"]["current_log"] is False
        # Use the complete historical inventory, including the separate dTM web root.
        paths = {line.split("\t", 1)[0].split("www/", 1)[1]
                 for line in (ROOT / "doc/audits/classic-web-inventory.tsv").read_text().splitlines()[1:]}
        assert len(paths) == 21
        for path in paths | {"dtm/cgi-bin/dtmcmd.cgi"}:
            for method in ("GET", "POST"):
                assert request(port, method, "/" + path)[0] == 404, (method, path)
    finally:
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=15)
    assert triage.read_bytes() == payload
    return {"archive_sha256": digest, "classic_web_files": 0, "release_handler_rejection": True,
            "core_aliases_and_renamed_dumps_excluded": True, "explicit_case_core_only": True,
            "pinned_rerun_header_options_and_both_output_formats": True, "stale_and_ambiguous_links_blocked": True,
            "installed_build_pair_and_nested_options": True, "installed_site_registry": True,
            "installed_navigation_export_and_live_case_guard": True, "retired_p1_routes_absent": True,
            "installed_weekday_refresh_and_no_p2_cgi": True,
            "native_schedule_refresh": True, "installed_launcher_triage_download": True,
            "grouped_rows_with_matrix_limit_one": 1001, "excluded_code_omitted": True,
            "original_cgi_get_and_post_blocked": len(paths),
            "installed_start_tests_and_private_catalog": True,
            "retired_routes_return_404": True, "original_log_unchanged": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    check_release_boundary()
    with TemporaryDirectory(prefix="opencti-native-web-") as workspace:
        print(json.dumps(exercise(Path(workspace).resolve(), args.archive.resolve()), indent=2))
