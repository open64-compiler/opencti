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

BUILD = runpy.run_path(str(ROOT / "validation/perl-free/build_release.py"))
SMOKE = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))


def check_release_boundary():
    for name in ("www/cgi-bin/dispatch", "lib/cti_artifact_cgi.py", "server.php", "test.cgi"):
        try:
            BUILD["verify_perl_free_entry"](name, b"")
        except ValueError:
            continue
        raise AssertionError(f"release accepted {name}")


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
    definition, schedule, failures = (root / name for name in ("source.json", "schedule.json", "failures.json"))
    definition.write_text(json.dumps({"schema": "opencti.classic-definition/v1", "rows": [
        {"options": str(logs / "test.opt"), "log": str(logs / "DAY/run.log"), "days": ["mon"]}]}))
    call([sys.executable, "-B", "-m", "cti.classic_refresh", "--definition", definition, "--schedule", schedule,
          "--output", failures, "--artifact-root", logs], release, env)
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
                                   "--classic-build", f"demo=Demo={logs}", "--classic-option-var", f"CTI_GROUPS={logs}",
                                   "--classic-registry-dir", release / "conf", "--classic-link-origin", "https://site.test",
                                   "--classic-triage-log", f"demo={triage}"],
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

        props = json.loads(get("/v1/classic-schedules/demo"))["data"]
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
        assert request(port, "GET", "/cgi-bin/get-build-log.cgi")[0] == 404
        assert request(port, "GET", "/cgi-bin/bucketize.cgi")[0] == 404
        assert request(port, "GET", "/cgi-bin/get-triage-log-file.cgi")[0] == 404
    finally:
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=15)
    assert triage.read_bytes() == payload
    return {"archive_sha256": digest, "classic_web_files": 0, "release_handler_rejection": True,
            "installed_build_pair_and_nested_options": True, "installed_site_registry": True,
            "native_schedule_refresh": True, "installed_launcher_triage_download": True,
            "grouped_rows_with_matrix_limit_one": 1001, "excluded_code_omitted": True,
            "retired_routes_return_404": True, "original_log_unchanged": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    check_release_boundary()
    with TemporaryDirectory(prefix="opencti-native-web-") as workspace:
        print(json.dumps(exercise(Path(workspace).resolve(), args.archive.resolve()), indent=2))
