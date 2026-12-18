"""Compare a real legacy campaign slice and exercise the installed release."""

import argparse
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import zipfile

from cti.adoption import capture_git_inputs
from cti.backends.docker import DockerWorker
from cti.campaign_routes import stock_run
from cti.catalog import Catalog
from cti.native_catalog import NATIVE_OPTIONS, prepare, read_stock_options, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, pack
from cti.store import Store, sha256

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UNIT = "Regression/lno"
NAMES = ("bug15841", "bug16160")
PATHS = ["cti_groups/Regression/tmconfig"] + [
    f"cti_groups/{UNIT}/{folder}/{test}.{extension}"
    for test in NAMES for folder, extension in (("Src", "c"), ("Src", "tmconfig"), ("Masters", "out"))
]
TESTS = {f"{UNIT}/{name}.c" for name in NAMES}


def inspect(image):
    return subprocess.check_output(["docker", "image", "inspect", "--format",
                                    "{{.Id}} {{.Os}}/{{.Architecture}}", image], text=True).split()


def packet(revision):
    return capture_git_inputs(ROOT, revision, PATHS, {
        "run.opt": Entry(0o644, (HERE / "run.opt").read_bytes()),
        "regression-suite.json": Entry(0o644, (HERE / "regression-suite.json").read_bytes()),
    })


def versions(worker):
    code, data, status = worker.run(uuid4().hex, "compiler-version", ["/usr/bin/gcc", "--version"], [], timeout=10)
    assert status == "exited" and code == 0, data
    return data.decode().splitlines()[0]


def parity(root, inputs, legacy, native, platform, *, tests=TESTS):
    old_worker = DockerWorker(legacy, platform=platform)
    new_worker = DockerWorker(native, platform=platform)
    gcc = versions(old_worker)
    assert gcc == versions(new_worker), "Compare the same GCC version in both workers"
    old = {name: entry for name, entry in inputs.items() if name != "regression-suite.json"}
    names = " ".join(Path(test).name for test in sorted(tests)).encode()
    lines = old["run.opt"].data.replace(b'export TESTS="' + names + b'"',
                                       b'export CASES="' + names + b'"\nexport TESTS="$CASES"')
    assert lines != old["run.opt"].data
    old["run.opt"] = Entry(0o644, lines)
    original = pack(old)
    selected = read_stock_options(old_worker, original, {}, {}, "oracle")["catalog"]
    returned, _ = stock_run(old_worker, original)
    store = Store.create(root / "parity")
    plan = resolve_plan(store, pack(inputs), native)
    assert plan["options_reader"] == NATIVE_OPTIONS and selected.keys() == tests
    assert {test["id"] for test in plan["tests"]} == tests
    result = execute(store, prepare(store, plan["id"])["run_key"])
    assert result["totals"] == [len(tests), len(tests), 0], result
    catalog = Catalog(store)
    evidence = {}
    for attempt in result["attempts"]:
        identifier, test = attempt["id"], attempt["test"]
        case = Path(test).stem
        prefix = f"{UNIT}/{case}"
        assert returned[prefix + ".result"].strip().decode() == attempt["tag"] == "SuccessExec"
        manifest = {item["path"]: item["sha256"] for item in catalog.manifests[identifier]["entries"]}
        assert manifest[case + ".out"] == sha256(returned[prefix + ".out"])
        master = inputs[f"groups/{UNIT}/Masters/{case}.out"].data
        master_digest = sha256(master)
        assert manifest[case + ".out.master"] == master_digest
        assert catalog.portable[identifier][2]["expected.out"] == master_digest
        observed = next(row["data"]["native_result"] for row in store.records()
                        if row["kind"] == "attempt" and row["key"][2] == test and "native_result" in row["data"])
        native_argv = {phase["phase"]: phase["steps"][0]["argv"] for phase in observed["phases"]}
        tools = selected[test]["options"]
        for phase in ("compile", "link"):
            script = returned[f"{prefix}.{phase}.sh"].decode()
            expanded = next((line.removeprefix("# ") for line in script.splitlines()
                             if line.startswith("# /usr/bin/gcc ")), None)
            assert expanded, script
            command = shlex.split(expanded)
            assert native_argv[phase][0] == tools["CC"] == "/usr/bin/gcc"
            assert "-O" + tools["OPT_LEVEL"] in native_argv[phase] and "-O" + tools["OPT_LEVEL"] in command
            for value in tools["CC_OPTIONS"].split():
                assert value in native_argv[phase] and value in command
            assert (case + ".c" if phase == "compile" else case + ".o") in command
        assert case in returned[prefix + ".run.sh"].decode() and native_argv["run"][0] == "./" + case
        assert tools["MASTER_FILE_PATH"] == "../Masters"
        evidence[test] = {"commands": native_argv, "verdict": attempt["tag"], "baseline_sha256": master_digest,
                          "stock_and_native_output_equal": True}
    return {"gcc": gcc, "legacy_and_native_cases": evidence}


def request(port, method, path, headers=None, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body=payload, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def call(argv, directory, env, code=0, *, timeout=90):
    result = subprocess.run([str(arg) for arg in argv], cwd=directory, env=env,
                            capture_output=True, timeout=timeout)
    assert result.returncode == code, (argv, result.returncode, result.stderr, result.stdout)
    return result.stdout


def packaged(root, inputs, archive, image, *, state=None):
    restricted = root / "path"
    restricted.mkdir()
    for name in ("docker", "python3"):
        executable = shutil.which(name)
        assert executable, name
        (restricted / name).symlink_to(executable)
    env = {**os.environ, "PATH": str(restricted)}
    assert not shutil.which("perl", path=env["PATH"])
    install = root / "installed"
    bootstrap = [sys.executable, "-B", ROOT / "tools/setup-opencti", "--install-dir", install,
                 "--archive", archive, "--port", "0"]
    if state is not None:
        bootstrap.extend(["--state-dir", state])
    else:
        state = install / "state"
    digest = sha256(archive.read_bytes())
    call([*bootstrap, "--sha256", "0" * 64], root, env, code=1)
    assert not (install / "start-dashboard").exists()
    call([*bootstrap, "--sha256", digest], root, env)
    launcher = install / "start-dashboard"
    assert launcher.read_bytes().startswith(b"#!/usr/bin/env python3\n")
    package, = (install / "releases").iterdir()
    assert not (package / "cti/adapters/legacy_options.pl").exists()
    entries = dict(inputs)
    test = f"{UNIT}/{NAMES[0]}.c"
    master = f"groups/{UNIT}/Masters/{NAMES[0]}.out"
    original = entries[master]
    deliberately_different = b"intentional local release replay mismatch\n"
    entries[master] = Entry(original.mode, deliberately_different)
    archive_file = root / "inputs.tar"
    archive_file.write_bytes(pack(entries))
    call([sys.executable, "-B", "-m", "cti.native_catalog", "--state-dir", state,
          "resolve", "--archive", archive_file, "--image", image], package, env)
    archive_file.unlink()
    assert inputs[master] == original

    log = root / "dashboard.log"
    with log.open("wb") as stream:
        server = subprocess.Popen([str(launcher)], cwd=root, env=env, stdout=stream, stderr=stream)
    try:
        for _ in range(200):
            match = re.search(r"OpenCTI listening on http://127\.0\.0\.1:(\d+)", log.read_text())
            if match:
                port = int(match[1])
                break
            if server.poll() is not None:
                raise AssertionError(log.read_text())
            time.sleep(.05)
        else:
            raise AssertionError(log.read_text())
        status, html = request(port, "GET", "/launch")
        assert status == 200
        # Include retired URLs as well as current Classic entry points.
        frozen = json.loads((ROOT / "validation/classic-cutover-closeout/inventory.json").read_text())
        paths = set(frozen["cgi_static_references"])
        for folder in ("www/cgi-bin", "dtm/www/cgi-bin"):
            paths.update(p.relative_to(ROOT).as_posix() for p in (ROOT / folder).glob("*.cgi"))
        for path in sorted(paths | {"dtm/www/cgi-bin/dTMState.php"}):
            url = "/" + path.removeprefix("www/")
            assert request(port, "GET", url)[0] == 404, url
        headers = {key.decode(): value.decode() for key, value in
                   re.findall(rb'<meta name="cti-browser-(token|intent)" content="([^"]+)">', html)}
        auth = {"Authorization": "Bearer " + headers["token"], "X-CTI-Intent": headers["intent"],
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
        ticket = uuid4().hex
        route = "/v1/test-launch/submissions"
        code, body = request(port, "POST", route, auth,
                             json.dumps({"request_id": ticket, "machine": "local", "compiler": image, "tests": [test]}))
        assert code == 200, body
        for _ in range(180):
            _, body = request(port, "GET", route + "/" + ticket)
            job, = json.loads(body)["data"]["jobs"]
            assert not job["error"], job
            if job["state"] == "completed":
                break
            time.sleep(.25)
        else:
            raise AssertionError(job)
        _, body = request(port, "GET", "/v1/attempts?run=" + job["run_id"])
        failed, = json.loads(body)["data"]["items"]
        assert failed["raw_tag"] == "DiffPgmOut"
        code, data = request(port, "GET", "/v1/attempts/" + failed["id"] + "/session-bundle")
        assert code == 200 and data.startswith(b"PK")
        bundle = root / "failure.zip"
        bundle.write_bytes(data)
        with zipfile.ZipFile(BytesIO(data)) as archived:
            spec = json.loads(archived.read("session.json"))
        assert any(item.get("sha256") == sha256(deliberately_different) for item in spec["requirements"])
    finally:
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=15)

    cli = [package / "tools/cti-session", "--state-dir", root / "sessions"]
    session = json.loads(call([*cli, "open", "--bundle", bundle, "--json", "--no-attach"], package, env))
    sid = session["session_id"]
    try:
        assert session["readiness"]["replay_ready"], session
        for phase, status in (("compile", 0), ("run", 0), ("compare", 1)):
            call([*cli, "phase", sid, phase], package, env, code=status)
    finally:
        call([*cli, "remove", sid], package, env)
    return {"archive_sha256": digest, "checksum_rejection": True, "python_launcher": True,
            "classic_cgi_routes_absent": len(paths), "classic_php_route_absent": True,
            "dashboard_submitted": test, "collected_verdict": "DiffPgmOut",
            "private_session_replayed": {"compile": 0, "run": 0, "compare": 1},
            "controller_perl_on_path": False, "original_master_preserved": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--native-image", default="opencti:b06-regression")
    parser.add_argument("--stock-image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    legacy, platform = inspect(args.stock_image)
    native, target = inspect(args.native_image)
    assert platform == target == "linux/arm64"
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint",
                    "/bin/sh", native, "-ec", "! command -v perl"], check=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    inputs = packet(revision)
    with tempfile.TemporaryDirectory(prefix="opencti-release-validation-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as folder:
        root = Path(folder).resolve()
        result = {"source_revision": revision, "platform": platform, "stock_worker": legacy, "native_worker": native,
                  "campaign": parity(root, inputs, legacy, native, platform),
                  "package": packaged(root, inputs, args.archive.resolve(), native)}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
