"""Exercise dashboard triage on captured Git sources in an isolated ARM64 Docker store."""

import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from secrets import token_hex, token_urlsafe
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PLATFORM = "linux/arm64"
PERF = "Perf/ex1"
UNIT = "Regression/Triage"
ERROR = UNIT + "/compiler_error.c"
DIAGNOSTIC = b"OPENCTI_TRIAGE_COMPILER_ERROR"


def plans(root, store, image):
    from cti.adoption import git, load_config
    from cti.backends.docker import DockerWorker
    from cti.config import ResourcePolicy
    from cti.launch_options import DEFAULT_PRESET
    from cti.native_catalog import pin_plan, resolve_plan
    from cti.snapshots import Entry, pack
    from cti.store import atomic_write, canonical
    from cti.test_launcher import selected_native_plan

    checkout = root / "suite"
    groups = checkout / "cti_groups"
    shutil.copytree(ROOT / "cti_groups/Perf", groups / "Perf", symlinks=True)
    src = groups / UNIT / "Src"
    src.mkdir(parents=True)
    (groups / "Regression/tmconfig").write_text("CHILDREN=Triage\nUNIT_DRIVER=regression.pl\n")
    (src / "compiler_error.c").write_bytes(b"#error " + DIAGNOSTIC + b"\nint main(void) { return 0; }\n")
    masters = groups / UNIT / "Masters"
    masters.mkdir()
    (masters / "compiler_error.out").write_bytes(b"")
    git(checkout, "init", "-q")
    git(checkout, "add", "--", "cti_groups")
    git(checkout, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    drafts = root / "drafts"
    drafts.mkdir(mode=0o700)
    config = root / "git.json"
    atomic_write(config, canonical({"checkout": str(checkout), "drafts": str(drafts),
                                    "state": str(root / "git-state"), "client_token": token_urlsafe(32)}))
    service, _ = load_config(config)
    revision = service.head()
    perf = {
        "run.opt": Entry(0o644, b"""export SELECTIONS=Perf/ex1
export RUN_TESTS=true
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export APP_LANG=CXX
export CXX=/usr/bin/g++
export UNIT_MAKEVARS="SPECIN SPECOUT"
export APPLICATION_SETUP_HOOKS=/tmp/opencti/input/dependencies/setup-perf.py
export Perf_ex1_SPECIN=test
export Perf_ex1_SPECOUT=train
"""),
        "dependencies/setup-perf.py": Entry(0o755, (HERE / "setup-perf.py").read_bytes()),
    }
    manifest = {"schema": "opencti.regression-suite/v1", "unit": UNIT,
                "worker": {"platform": PLATFORM, "compiler": "/usr/bin/gcc"},
                "cases": {"compiler_error.c": {"allow_overrides": True}}}
    regression = {
        "run.opt": Entry(0o644, b"""export SELECTIONS=Regression/Triage
export TESTS=compiler_error.c
export CC=/usr/bin/gcc
export DATA_MODE=
export DATA_MODE_CHECK=false
export OPT_LEVEL=0
export MASTER_FILE_PATH="../Masters"
"""),
        "regression-suite.json": Entry(0o644, canonical(manifest)),
    }
    docker = DockerWorker(image, platform=PLATFORM)
    ids = []
    for case, source, worker in ((PERF, "cti_groups/Perf", perf), (ERROR, "cti_groups/" + UNIT, regression)):
        review = service.repositories.preview("default", "HEAD", revision, source, "")
        assert review["tests"] == [case], review
        service.repositories.enroll(review["id"], [case])
        plan = resolve_plan(store, pack(worker), image, source_review=(service, review["id"]),
                            resource_policy=ResourcePolicy({"local-docker": {"platform": PLATFORM}}))
        assert plan["git_source"]["revision"] == revision and plan["git_source"]["review"] == review["id"]
        compiler = "g++" if case == PERF else "gcc"
        code, version, state = docker.run(token_hex(16), "triage-probe", ["/usr/bin/" + compiler, "-dumpfullversion"],
                                          [], timeout=10)
        assert code == 0 and state == "exited" and version.strip(), version
        label = f"{compiler} {version.decode().strip()}"
        packet, selected = selected_native_plan(store, plan, [case], label, DEFAULT_PRESET, "", [])
        ids.append(pin_plan(store, packet, selected)["id"])
    # Neither execution nor the dashboard may depend on a working Git tree or enrollment cache.
    checkout.rename(root / "offline")
    service.root.rename(root / "offline-state")
    return ids


def capture(root, store, image):
    from cti.catalog import Catalog
    from cti.ingest import archive_files
    from cti.native_catalog import prepare
    from cti.native_harness import execute
    from cti.snapshots import archive_entries, work_links

    ids = []
    for plan_id, verdict in zip(plans(root, store, image), ("DiffPgmOut", "CompileErr")):
        prepared = prepare(store, plan_id)
        attempt, = execute(store, prepared["run_key"])["attempts"]
        aid = attempt["id"]
        ids.append(aid)
        roles = Catalog(store).portable[aid][2]
        raw = store.read_object(roles["results.tar"])
        files = archive_files(raw, work_links(raw))
        inputs = archive_entries(store.read_object(roles["inputs.tar"]), allow_links=True)
        assert attempt["tag"] == verdict, attempt
        if verdict == "DiffPgmOut":
            assert inputs["groups/Perf/ex1/Src/data/train/output/ex1.out"].data == b"97\n"
            assert files["work/Perf/ex1/run/00000001/ex1.out"] == b"98\n"
            assert b"< 98\n---\n> 97" in files["work/Perf/ex1/compare.results"]
        else:
            assert b"error: #error " + DIAGNOSTIC in files["work/Regression/Triage/compiler_error.err"]
    return ids


def verify_sessions(sessions, before, ids):
    """The two inspection sessions must retain the captured failed work, including diagnostics."""
    expected = {ids[0]: ("compare.results", "< 98\n---\n> 97"),
                ids[1]: ("compiler_error.err", "error: #error " + DIAGNOSTIC.decode())}
    for path in sessions.root.glob("*/session.json"):
        session = json.loads(path.read_text())
        attempt = session["attempt_id"]
        filename, diagnostic = expected.pop(attempt)
        assert session["initialized"] and json.loads(path.with_name("readiness.json").read_text())["accepted"]
        assert session["capture_files"] == before.portable[attempt][2]
        assert session["test_directory"] == before.portable[attempt][1]["unit"]
        output = sessions.docker.call("exec", session["container"], "/usr/bin/cat", session["cwd"] + "/" + filename)
        assert diagnostic in output.stdout
    assert not expected, "Missing private debugging session"


def read_triage(port, store, before, ids):
    """Match each API description to the pinned plan, not a live checkout or compiler."""
    rows = []
    client = HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        for aid in ids:
            client.request("GET", f"/v1/attempts/{aid}/triage")
            response = client.getresponse()
            assert response.status == 200, response.status
            row = json.loads(response.read())["data"]
            plan = json.loads(store.read_object(before.portable[aid][2]["plan.json"]))
            assert row["revision"] == plan["git_source"]["revision"]
            assert row["compiler"] == plan["launch_settings"]["compiler"]
            assert row["image"] == plan["image_id"]
            assert row["replay_available"] and row["terminal_available"] and not row["missing"]
            rows.append(row)
    finally:
        client.close()
    perf, error = rows
    assert (perf["test"], perf["expected"], perf["actual"]) == (PERF, "97\n", "98\n")
    assert (perf["first_difference"], perf["first_column"]) == (1, 2)
    assert error["test"] == ERROR and "gcc -O0 -c compiler_error.c" in error["command"]
    assert DIAGNOSTIC.decode() in error["diagnostic"]
    return rows


def incomplete_fixture(root):
    from cti.ingest import Batch
    from cti.records import identity
    from cti.store import Store

    other = Store.create(root / "partial")
    key = ["examples", "incomplete", "Regression/Partial/missing.c", "original"]
    batch = Batch()
    batch.add("campaign", key[:1], {"label": "Examples"})
    batch.add("test", [key[0], key[2]], {"label": key[2]})
    batch.add("run", key[:2], {"label": "Incomplete collection", "state": "incomplete"})
    batch.add("attempt", key, {"status": "failed", "label": key[2], "raw_tag": "CompileErr"})
    batch.artifact(key, {}, missing=["missing.env", "missing.compile.sh"])
    other.commit("partial", batch.records, batch.objects)
    return other, identity("attempt", key)


def verify_dashboard(store, ids):
    from cti.catalog import Catalog
    from cti.serve import make_server
    from tools.cti_session.cli import Sessions

    before = Catalog(store)
    partial, unavailable = incomplete_fixture(store.root.parent)
    sessions = Sessions(store.root / "debug-sessions")
    try:
        with make_server(0, store.root, enable_replay=True, overview_sources=[f"Partial={partial.root}"]) as server:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                evidence = read_triage(server.server_address[1], store, before, ids)
                command = ["node", str(HERE / "browser.cjs"), origin, *ids, unavailable]
                output = subprocess.check_output(command, cwd=ROOT, text=True, timeout=300)
                result = json.loads(output)
                assert read_triage(server.server_address[1], store, before, ids) == evidence
            finally:
                server.shutdown()
                thread.join()
        assert [result[name]["attempt"] for name in ("perf", "compiler")] == ids
        verify_sessions(sessions, before, ids)
    finally:
        for path in sessions.root.glob("*/session.json"):
            sessions.remove(path.parent.name, quiet=True)
    # Reconstruct catalog state from the journal, rechecking every stored object digest.
    store.recover()
    after = Catalog(store)
    assert not (partial.root / "debug-sessions").exists()
    assert set(after.items["attempt"]) == set(ids)
    for aid in ids:
        assert after.items["attempt"][aid] == before.items["attempt"][aid]
        assert after.manifests[aid] == before.manifests[aid]
        assert after.portable[aid] == before.portable[aid]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:triage-arm64", help="Local ARM64 worker with GCC, G++, Make and Python")
    parser.add_argument("--package", type=Path, default=ROOT, help="Use this installation's cti, web and tools")
    args = parser.parse_args()
    package = args.package.resolve()
    if not (package / "cti/serve.py").is_file():
        parser.error("--package must name an OpenCTI installation")
    sys.path.insert(0, str(package))
    from cti.store import Store

    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True).split()
    assert platform == PLATFORM, "Use a local Linux ARM64 worker image"
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if Path(chrome).is_file():
        os.environ.setdefault("CTI_CHROME_PATH", chrome)
    temp_root = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with TemporaryDirectory(prefix="cti-dashboard-triage-", dir=temp_root) as tmp:
        root = Path(tmp).resolve()
        store = Store.create(root / "store")
        ids = capture(root, store, image)
        result = verify_dashboard(store, ids)
    print(json.dumps({"worker_image": image, "platform": platform, **result, "terminal_sessions_verified": 2,
                      "original_evidence_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
