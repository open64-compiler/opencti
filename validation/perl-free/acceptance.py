"""Exercise the unpacked native distribution, post-build comparison and replay."""

import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.snapshots import Entry, pack


def call(args, cwd, env, expect=0, *, as_json=False):
    result = subprocess.run(list(map(str, args)), cwd=cwd, env=env, capture_output=True, timeout=300)
    if result.returncode != expect or (as_json and not result.stdout):
        raise RuntimeError(f"{args!r} exited {result.returncode}: {result.stderr.decode(errors='replace')}")
    return json.loads(result.stdout) if as_json else result.stdout


def request(base, method, path, body=None, headers=None):
    address = urlsplit(base)
    client = HTTPConnection(address.hostname, address.port, timeout=10)
    try:
        client.request(method, path, body, headers or {})
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


def native_wrappers():
    data = {
        "run.opt": b"export SELECTIONS='Applications/Demo ScriptSuites/Demo'\n",
        "groups/Applications/Demo/tmconfig": b"UNIT_DRIVER=application.pl\n",
        "groups/Applications/Demo/Src/Makefile": b"compile:\n\ttrue\nvalidate:\n\ttouch compare.results\n",
        "groups/ScriptSuites/Demo/tmconfig": b"UNIT_DRIVER=script-driver.pl\n"
            b"SCRIPT_TEST_COLLECTION_HOOK=/tmp/opencti/input/dependencies/collect.sh\n"
            b"SCRIPT_TEST_INVOKER=./case.sh\nRUN_TESTS_CHECK_EXIT=true\nOUTPUT_COMPARE=false\n",
        "groups/ScriptSuites/Demo/Src/case.sh": b"#!/bin/sh\nexit 0\n",
        "dependencies/collect.sh": b"#!/bin/sh\nprintf 'case.sh\\n'\n",
    }
    return pack({name: Entry(0o755 if name.endswith(".sh") else 0o644, raw) for name, raw in data.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--candidate-image", required=True, help="Controlled compiler build that sets OPENCTI_TEST_FAIL")
    parser.add_argument("--dsl-image", help="Optional Perl-free OpenPy image ID")
    parser.add_argument("--dsl-packet", type=Path, help="Pinned Phase 4 relocated-inputs.tar")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.dsl_image) != bool(args.dsl_packet):
        parser.error("Supply both --dsl-image and --dsl-packet for the DSL acceptance cases")
    out = args.output.resolve()
    out.mkdir(mode=0o700)
    with tarfile.open(args.archive) as archive:
        for member in archive:
            assert member.isfile() and member.name.startswith("opencti/") and ".." not in Path(member.name).parts
            assert not member.name.endswith((".pl", ".pm", ".cgi"))
            archive.extract(member, out)
    install = out / "opencti"
    assert not (install / "cti/test_manager.py").exists()
    restricted = out / "path"
    restricted.mkdir()
    for command in ("python3", "docker"):
        target = shutil.which(command)
        assert target is not None
        (restricted / command).symlink_to(target)
    env = {**os.environ, "PATH": str(restricted)}
    assert shutil.which("perl", path=env["PATH"]) is None
    images = [args.image, args.candidate_image]
    if args.dsl_image:
        images.append(args.dsl_image)
    for image in images:
        call(["docker", "run", "--rm", "--pull=never", "--network", "none", "--platform", "linux/amd64",
              "--entrypoint", "/bin/sh", image, "-ec", "! command -v perl && test ! -e /opt/cti/bin/TM.pl "
              "&& test -z \"$(find / -xdev \\( -type f -o -type l \\) "
              "\\( -iname '*.pl' -o -iname '*.pm' -o -name 'libperl.so*' \\) -print -quit)\""], install, env)

    state = out / "installation/state"
    call([sys.executable, "-B", "tools/setup-opencti", "--install-dir", state.parent, "--port", "0"], install, env)
    group = out / "groups/Regression/Release"
    (group / "Src").mkdir(parents=True)
    (group / "Masters").mkdir()
    (group / "tmconfig").write_text("UNIT_DRIVER=regression.pl\nRUN_TESTS_PAD_OUTPUT=false\n")
    (group / "Src/verify.c").write_text('''#include <stdio.h>
int main(void) {
#ifdef OPENCTI_TEST_FAIL
  puts("changed");
#else
  puts("approved");
#endif
  return 0;
}
''')
    (group / "Masters/verify.out").write_text("approved\n")
    test = "Regression/Release/verify.c"
    paths = out / "tests.txt"
    paths.write_text(test + "\n")
    revision, candidate = "a" * 40, "b" * 40
    prefix = [sys.executable, "-B", "-m", "cti.post_build", "--state-dir", state]
    inputs = ["--groups", out / "groups", "--tests", paths]
    baseline = call([*prefix, "run", *inputs, "--revision", revision, "--image", args.image],
                    install, env, expect=2, as_json=True)
    assert (baseline["passed"], baseline["failed"], baseline["worker"]["harness"]) == (1, 0, "native"), baseline
    call([*prefix, "approve", "--revision", revision], install, env)
    newer = call([*prefix, "run", *inputs, "--revision", candidate, "--image", args.candidate_image],
                 install, env, expect=1, as_json=True)
    assert newer["new_regressions"] == [test] and newer["failed"] == 1
    assert newer["reference"]["revision"] == revision

    packet = out / "wrappers.tar"
    packet.write_bytes(native_wrappers())
    resolver = [sys.executable, "-B", "-m", "cti.native_catalog", "--state-dir", state]
    plan = json.loads(call([*resolver, "resolve", "--archive", packet, "--image", args.image], install, env))
    assert {test["driver"] for test in plan["tests"]} == {"script", "application"}
    call([*resolver, "prepare", plan["id"], "--run-key", "wrappers"], install, env)
    wrappers = json.loads(call([sys.executable, "-B", "-m", "cti.native_harness", "--state-dir", state,
                                "run", "wrappers"], install, env))
    assert wrappers["totals"] == [2, 2, 0], wrappers
    call([install / "tools/cti-gpu", "--help"], install, env)
    dsl_verdicts = {}
    if args.dsl_image:
        dsl = json.loads(call([*resolver, "resolve", "--archive", args.dsl_packet, "--image", args.dsl_image], install, env))
        call([*resolver, "prepare", dsl["id"], "--run-key", "dsl"], install, env)
        result = json.loads(call([sys.executable, "-B", "-m", "cti.native_harness", "--state-dir", state,
                                  "run", "dsl"], install, env))
        dsl_verdicts = {attempt["test"].rsplit("/", 1)[-1]: attempt["tag"] for attempt in result["attempts"]}
        assert dsl_verdicts == {"mla-cpu": "SuccessExec", "numerical-mismatch": "DiffPgmOut",
                               "gemm-cuda": "SuccessExec", "expected-diagnostic": "SuccessExec",
                               "diagnostic-mismatch": "DiagnosticMismatch"}, dsl_verdicts

    command = [state.parent / "start-dashboard"]
    with (out / "service.log").open("w") as log:
        server = subprocess.Popen(command, cwd=install, env=env, stdout=log, stderr=log)
    try:
        for _ in range(200):
            lines = (out / "service.log").read_text().splitlines()
            if lines and lines[0].startswith("OpenCTI listening on"):
                url = lines[0].split()[-1]
                break
            if server.poll() is not None:
                raise RuntimeError((out / "service.log").read_text())
            time.sleep(.05)
        else:
            raise RuntimeError("Native dashboard failed to start")
        code, html = request(url, "GET", "/launch")
        assert code == 200 and b"Submit tests" in html
        catalog = json.loads(request(url, "GET", "/v1/test-launch/catalog")[1])["data"]
        available = next(row for row in catalog["tests"] if row["id"] == "Applications/Demo")
        assert available["choices"] == [{"compiler": args.image, "machine": "local",
                                         "preset": "Suite defaults", "editable": True}], available
        credentials = dict(re.findall(rb'<meta name="cti-browser-(token|intent)" content="([^"]+)">', html))
        headers = {"Authorization": "Bearer " + credentials[b"token"].decode(),
                   "X-CTI-Intent": credentials[b"intent"].decode(), "Origin": url,
                   "Content-Type": "application/json"}
        ticket = uuid4().hex
        payload = json.dumps({"request_id": ticket, "machine": "local", "compiler": args.image,
                              "tests": [available["id"]]})
        route = "/v1/test-launch/submissions"
        assert request(url, "POST", route, payload, {"Content-Type": "application/json"})[0] == 401
        status, body = request(url, "POST", route, payload, headers)
        assert status == 200, body
        for _ in range(180):
            job = json.loads(request(url, "GET", f"{route}/{ticket}")[1])["data"]["jobs"][0]
            assert not job["error"], job
            if job["state"] == "completed":
                break
            time.sleep(.5)
        else:
            raise RuntimeError(f"Launcher job did not complete: {job}")
        launch_run = json.loads(request(url, "GET", "/v1/runs/" + job["run_id"])[1])["data"]
        assert launch_run["totals"] == [1, 1, 0], launch_run
        assert job["results"] == "/?run=" + job["run_id"]
        run = urlsplit(newer["dashboard_url"]).query
        attempts = json.loads(request(url, "GET", "/v1/attempts?" + run)[1])["data"]
        failed = next(row for row in attempts["items"] if row["label"] == test)
        assert failed["raw_tag"] == "DiffPgmOut", failed
        code, data = request(url, "GET", "/v1/attempts/" + failed["id"] + "/session-bundle")
        assert code == 200 and data.startswith(b"PK"), data[:1024]
        bundle = out / "failure-replay.zip"
        bundle.write_bytes(data)
        assert len(catalog["tests"]) > 200
    finally:
        server.terminate()
        server.wait(timeout=15)

    sessions = [install / "tools/cti-session", "--state-dir", out / "sessions"]
    opened = json.loads(call([*sessions, "open", "--bundle", bundle, "--json", "--no-attach"], install, env))
    sid = opened["session_id"]
    try:
        assert opened["readiness"]["replay_ready"]
        for phase in ("compile", "run", "compare"):
            call([*sessions, "phase", sid, phase], install, env, expect=1 if phase == "compare" else 0)
    finally:
        call([*sessions, "remove", sid], install, env)
    result = {"controller_perl_on_path": False, "workers_without_perl": images, "dsl_verdicts": dsl_verdicts,
              "catalog_tests": len(catalog["tests"]), "native_wrappers": wrappers["totals"],
              "launcher_totals": launch_run["totals"],
              "approved_baseline_passed": baseline["passed"], "new_regression": test,
              "dashboard_failure": failed["id"], "offline_replay": True}
    (out / "receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    print(out / "receipt.json")


if __name__ == "__main__":
    main()
