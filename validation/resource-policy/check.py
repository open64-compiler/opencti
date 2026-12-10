"""Qualify the stored resource policy with real local Docker capture and replay."""

from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adapters import native_dsl
from cti.catalog import Catalog
from cti.config import load_config
from cti.native_catalog import prepare, resolve_plan, retained_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store, canonical
from tools.cti_session.portable import unpack_bundle

MIB = 1024 * 1024
SIZE = 40
CAPTURE = 64
FIXTURE = runpy.run_path(str(ROOT / "validation/cutover/check_local.py"))


def run(*args, expected=0):
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=150)
    assert proc.returncode == expected, (args, proc.stdout, proc.stderr)
    return proc.stdout


def packet(platform):
    oracle = b"expected marker\n"
    producer = b"""from pathlib import Path
with Path('actual.bin').open('wb') as output:
    for _ in range(40):
        output.write(b'X' * (1024 * 1024))
"""
    comparator = b"""from pathlib import Path
import sys
try:
    matches = Path(sys.argv[1]).read_bytes() == Path('actual.bin').read_bytes()
except OSError:
    sys.exit(4)
sys.exit(0 if matches else 1)
"""
    cases = [{
        "name": "large-mismatch", "target": platform, "inputs": ["produce.py", "compare.py"],
        "oracle": ["oracle.txt"], "phases": [
            {"name": "run", "commands": [["python3", "produce.py"]], "outputs": ["actual.bin"]},
            {"name": "compare", "commands": [["python3", "compare.py", "@dependency:oracle.txt"]],
             "timeout_seconds": 75},
        ],
    }, {
        "name": "second-case", "target": platform, "inputs": ["case.py"],
        "phases": [{"name": "frontend", "commands": [["python3", "case.py"]]}],
    }]
    entries = {"dsl.json": Entry(0o644, canonical({"schema": native_dsl.SPEC, "unit": "Policy", "cases": cases})),
               "dependencies/oracle.txt": Entry(0o444, oracle)}
    for name, payload in (("large-mismatch/produce.py", producer), ("large-mismatch/compare.py", comparator),
                          ("second-case/case.py", b'print("second DSL case")\n')):
        entries["groups/DSL/Policy/Src/" + name] = Entry(0o644, payload)
    return pack(entries), sha256(oracle).hexdigest()


def download(store, file, attempt, object_id):
    expected = sha256()
    server = make_server(0, store.root)
    thread = Thread(target=server.serve_forever)
    thread.start()
    connection = HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    try:
        connection.request("GET", "/v1/artifacts/" + object_id)
        with connection.getresponse() as reply:
            assert reply.status == 200 and int(reply.getheader("Content-Length")) == SIZE * MIB
            for block in iter(lambda: reply.read(MIB), b""):
                expected.update(block)
        assert expected.hexdigest() == object_id
        connection.request("GET", f"/v1/attempts/{attempt}/session-bundle")
        with connection.getresponse() as reply:
            if reply.status != 200:
                raise AssertionError(reply.read(1024))
            with file.open("wb") as stream:
                for block in iter(lambda: reply.read(MIB), b""):
                    stream.write(block)
    finally:
        connection.close()
        server.shutdown()
        thread.join()
        server.server_close()


def main():
    image = run("docker", "image", "inspect", "--format", "{{.Id}}", "opencti:cutover-local").strip()
    platform = run("docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}").strip()
    with TemporaryDirectory(prefix="opencti-resource-policy-") as directory:
        root = Path(directory).resolve()
        store = Store.create(root / "state")
        config = root / "config.json"
        defaults = {"capture_mib": 24, "file_mib": 32, "cpus": 2, "timeout_seconds": 120}
        overrides = {"capture_mib": CAPTURE, "file_mib": 96, "memory_mib": 1024, "phase_timeout_seconds": 90}
        settings = {"platform": platform, "defaults": defaults, "harnesses": {"open64-dsl": overrides}}
        config.write_bytes(canonical({"port": 0, "resources": {"local-docker": settings}}))
        _, policy = load_config(config)
        _, application = FIXTURE["capture_application"](root / "app")
        ordinary = resolve_plan(store, application, image, resource_policy=policy)
        assert all(ordinary["resources"][key] == value for key, value in defaults.items())
        assert ordinary["resources"]["platform"] == platform
        packet_bytes, oracle = packet(platform)
        inputs = root / "inputs.tar"
        inputs.write_bytes(packet_bytes)
        cli = [sys.executable, "-B", "-m", "cti.native_catalog", "--state-dir", str(store.root), "--config", str(config)]
        plan = json.loads(run(*cli, "resolve", "--archive", str(inputs), "--image", image))
        assert all(plan["resources"][key] == value for key, value in {**defaults, **overrides}.items())
        assert len(plan["tests"]) == 2
        first, second = plan["tests"]
        assert [item["timeout"] for item in first["recipe"]["phases"]] == [90, 75]
        assert second["recipe"]["phases"][0]["timeout"] == 90

        # Changing the config affects only new plans. Remove the original packet and
        # execute and replay the first pinned plan entirely from retained inputs.
        overrides["capture_mib"] = 8
        config.write_bytes(canonical({"resources": {"local-docker": settings}}))
        later = json.loads(run(*cli, "resolve", "--archive", str(inputs), "--image", image))
        assert later["id"] != plan["id"] and later["resources"]["capture_mib"] == 8
        assert retained_plan(store, plan["id"]) == plan
        inputs.unlink()
        prepare(store, plan["id"], "resource-policy")
        result = execute(store, "resource-policy")
        assert result["totals"] == [2, 1, 1], result
        failure = next(item for item in result["attempts"] if item["test"].endswith("/large-mismatch"))
        assert failure["tag"] == "DiffPgmOut"
        catalog = Catalog(store)
        entry = next(item for item in catalog.manifests[failure["id"]]["entries"] if item["path"] == "actual.bin")
        bundle = root / "replay.zip"
        download(store, bundle, failure["id"], entry["sha256"])
        assert bundle.stat().st_size > SIZE * MIB
        with unpack_bundle(bundle) as saved_spec:
            spec = json.loads(saved_spec.read_bytes())
            assert spec["resources"] == plan["resources"]
            assert any(tree["id"] == "dependencies" and tree["read_only"] for tree in spec["trees"])

        session_cli = [str(ROOT / "tools/cti-session"), "--state-dir", str(root / "sessions")]
        receipt = json.loads(run(*session_cli, "open", "--bundle", str(bundle), "--no-attach", "--json"))
        session_id = receipt["session_id"]
        try:
            hashes = run(*session_cli, "exec", session_id, "--", "sha256sum", "actual.bin",
                         "/opencti-dsl-dependencies/oracle.txt")
            assert [line.split()[0] for line in hashes.splitlines()] == [entry["sha256"], oracle], hashes
            write_probe = """import errno
from pathlib import Path
try:
    Path("/opencti-dsl-dependencies/oracle.txt").write_text("changed")
except OSError as exc:
    assert exc.errno == errno.EROFS, exc
else:
    raise SystemExit("the original oracle mount accepted a write")
"""
            run(*session_cli, "exec", session_id, "--", "python3", "-c", write_probe)
            run(*session_cli, "phase", session_id, "run")
            run(*session_cli, "phase", session_id, "compare", expected=1)
            assert run(*session_cli, "exec", session_id, "--", "sha256sum", "actual.bin").split()[0] == entry["sha256"]
        finally:
            run(*session_cli, "remove", session_id)
        assert json.loads(run(*session_cli, "list", "--json")) == []
        assert store.read_object(entry["sha256"], max_bytes=SIZE * MIB) == b"X" * (SIZE * MIB)
        assert retained_plan(store, plan["id"]) == plan
        print(json.dumps({"platform": platform, "verified_cases": 2, "artifact_bytes": SIZE * MIB,
                          "capture_mib": CAPTURE, "provider_capture_mib": defaults["capture_mib"],
                          "dsl_override_pinned_for_all_cases": True, "changed_config_applies_to_next_plan": True,
                          "artifact_and_replay_downloads_verified": True, "replayed_comparison": "DiffPgmOut",
                          "original_oracle_read_only_in_replay": True, "original_plan_and_evidence_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
