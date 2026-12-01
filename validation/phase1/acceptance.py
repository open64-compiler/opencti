"""Reproduce the bounded, local Phase 1 acceptance run in a fresh output root."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.catalog import identity
from cti.ingest import Evidence, PHASE0, import_phase0, row
from cti.serve import make_server
from cti.store import Store, sha256
from tools.cti_session import dashboard


@contextmanager
def service(store, bindings=None, docker_config=None):
    with make_server(0, store.root, bindings, docker_config) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            thread.join()


def read_json(url, path):
    client = HTTPConnection(url.rsplit(":", 1)[0].split("//", 1)[1], int(url.rsplit(":", 1)[1]), timeout=5)
    try:
        client.request("GET", path)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} returned HTTP {response.status}")
        return json.load(response)["data"]
    finally:
        client.close()


def execute(output, name, args, env=None):
    result = subprocess.run(args, env=env, cwd=ROOT, capture_output=True, timeout=180)
    (output / (name + ".stdout")).write_bytes(result.stdout)
    (output / (name + ".stderr")).write_bytes(result.stderr)
    if result.returncode:
        raise RuntimeError(f"{name} failed with exit status {result.returncode}; see {output / (name + '.stderr')}")
    return {"command": args, "returncode": result.returncode}


def make_scale(root):
    store = Store.create(root)
    records = [
        row("campaign", ["generated"], {"label": "Generated 10,000-attempt control", "group": "scale"}),
        row("run", ["generated", "run"], {"label": "generated", "state": "completed", "totals": [10000, 10000, 0]}),
    ]
    for number in range(10000):
        name = f"generated-{number:04d}"
        records.extend([
            row("test", ["generated", name], {"label": name}),
            row("attempt", ["generated", "run", name, "original"],
                {"label": name, "status": "passed", "category": "passed"}),
        ])
    store.commit("generated-scale-control", records)
    return store


def make_bindings(output):
    source = PHASE0 / "legacy/evidence/ft18-001/portable-kit"
    capsule = output / "test-capsule"
    shutil.copytree(source, capsule)
    registry = dashboard.Registry(output / "test-registry")
    record = registry.register(SimpleNamespace(
        spec=capsule / "session.json", capture=None, label="FT18 acceptance", test=None, log=None,
        dashboard_url=None, session_state=output / "test-sessions", inspection_only=False, image_archive=None,
    ))
    config = output / "test-bindings.json"
    attempt_id = identity("attempt", ["failures", "FT18", "portable output mismatch", "original"])
    config.write_text(json.dumps({"registry": str(registry.root), "bindings": {attempt_id: record["id"]}}))
    return config, record


def evidence_inventory():
    roots = [PHASE0 / "reference/evidence/reference-001"] + [
        PHASE0 / "legacy/evidence" / name for name in ("run-002", "ft11-005", "ft18-001", "ft19-001")
    ]
    return {str(path.relative_to(ROOT)): sha256(path.read_bytes())
            for root in roots for path in sorted(root.rglob("*")) if path.is_file() and not path.is_symlink()}


def accepted_bundle(path):
    with ZipFile(path) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        for entry in manifest["entries"]:
            if entry["sha256"] is not None and sha256(bundle.read("files/" + entry["path"])) != entry["sha256"]:
                raise ValueError("downloaded bundle digest mismatch")
        if not manifest["requirements"] or not manifest["mounts"]:
            raise ValueError("the bundle must identify excluded runtime requirements and mounts")
        return manifest


def run(output, node):
    environment = {**os.environ, "CTI_TEST_PYTHON": sys.executable}
    if sys.platform == "darwin" and "CTI_CHROME_PATH" not in environment:
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            environment["CTI_CHROME_PATH"] = chrome
    commands = {
        "phase_checks": execute(output, "phase-checks", ["sh", "validation/phase1/check.sh"], environment),
        "documentation": execute(output, "docs-check", [sys.executable, "-B", "doc/tools/build_docs.py", "--check"]),
    }
    before = evidence_inventory()
    reference = Evidence(PHASE0 / "reference/evidence/reference-001")
    if reference.json("summary.json")["worker_removed"] is not True:
        raise ValueError("retained reference does not document worker removal")
    live = Store.create(output / "state")
    first = import_phase0(live)
    live.checkpoint()
    if import_phase0(live) != first:
        raise ValueError("identical import created additional transactions")
    with service(live) as url:
        previous = read_json(url, "/v1/runs?limit=100")
    restored = live.export(output / "restored")
    live.database.unlink()
    if restored.recover() != first[-1] or live.recover() != first[-1] or restored.records() != live.records():
        raise ValueError("checkpoint restore did not reproduce the original state")
    with sqlite3.connect(restored.database) as database:
        database.execute("PRAGMA user_version=0")
    scale = make_scale(output / "scale")
    bindings, registration = make_bindings(output)
    calls = []

    def record_dispatch(args, **options):
        calls.append({"program": args[0], "registration": registration["id"], "call": args[-1]})
        return SimpleNamespace(stdout="71\n")

    native = SimpleNamespace(run=record_dispatch, SubprocessError=subprocess.SubprocessError)
    head_before = (restored.root / "head.json").read_bytes()
    with patch.object(dashboard, "subprocess", native), service(restored, bindings) as url, service(scale) as scale_url:
        if read_json(url, "/v1/runs?limit=100") != previous:
            raise ValueError("restart changed the retained results")
        commands["browser"] = execute(output, "browser", [
            node, "validation/phase1/browser.cjs", url, scale_url, str(output),
        ], environment)
    with sqlite3.connect(restored.database) as database:
        if database.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("the service reused an obsolete projection schema")
    if len(calls) != 1 or registration["id"] not in calls[0]["call"]:
        raise ValueError("unexpected native Terminal handoff")
    if (restored.root / "head.json").read_bytes() != head_before or evidence_inventory() != before:
        raise ValueError("browsing changed the committed results or source evidence")
    # Revalidate the portable session with the original service stopped.
    registry = dashboard.Registry(output / "test-registry")
    spec = registry.validate(registry.get(registration["id"]))
    if spec["cwd"] != registration["cwd"]:
        raise ValueError("standalone registry resolved a different test directory")
    manifest = accepted_bundle(output / "ft18-inspected-bundle.zip")
    coverage = json.loads((ROOT / "validation/phase1/coverage.json").read_text())
    for info in coverage["technical_checks"].values():
        if any(not (output / filename).is_file() and filename != "summary.json" for filename in info["evidence"]):
            raise ValueError("an expected coverage artifact is absent")
    (output / "coverage.json").write_text(json.dumps(coverage, indent=2) + "\n")
    browser = json.loads((output / "browser-observations.json").read_text())
    summary = {
        "status": "pass_for_local_phase1_technical_subset",
        "reference_revision": "c6e06a8",
        "implementation_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "platform": platform.platform(),
        "browser": browser["browser"],
        "performance": browser["performance"],
        "source_hashes": before,
        "source_evidence_unchanged": True,
        "import_transactions": first,
        "checkpoint_restored_without_reimport": True,
        "sqlite_projection_schema_rebuilt": True,
        "phase0_worker_removal_retained": True,
        "standalone_registry_verified_after_shutdown": True,
        "coverage": "coverage.json",
        "downloaded_manifest_entries": len(manifest["entries"]),
        "native_dispatch": "validated existing registry with sandboxed Terminal dispatch adapter",
        "actual_terminal_spawned": False,
        "commands": commands,
        "formal_peer_signoff": "pending_reviewed_human_decision",
        "production_route_changes": False,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({key: summary[key] for key in ("status", "browser", "formal_peer_signoff")}, indent=2))
    print("Acceptance record:", output / "summary.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("acceptance output must be outside the source checkout")
    try:
        output.mkdir(mode=0o700)
        run(output, args.node)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Phase 1 acceptance: {exc}\n")


if __name__ == "__main__":
    main()
