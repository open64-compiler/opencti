"""Exercise the destructive Phase 2 gate in a fresh local linux/amd64 store."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
from urllib.request import ProxyHandler, build_opener
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.ingest import Batch, Evidence, PHASE0, import_phase0, row
from cti.records import StoreError
from cti.snapshots import archive_entries, file_bytes
from cti.store import Store, canonical, sha256
from tools.cti_session.capture import digest
from validation.phase1.acceptance import read_json, service
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require, row_for
from validation.phase2.check_p2_05 import capture_case, standalone, verify_dashboard

LEGACY = {
    "run-002": ("FT01–FT03", "verify_evidence.py"),
    "ft04-002": ("FT04", "verify_ft04.py"),
    "ft05-001": ("FT05", "verify_ft05.py"),
    "ft06-002": ("FT06", "verify_ft06.py"),
    "ft07-002": ("FT07", "verify_ft07.py"),
    "ft08-001": ("FT08", "verify_ft08.py"),
    "ft17-001": ("FT17", None),
}
CORPUS = PHASE0 / "legacy/evidence"


def command(output, name, argv, *, expected=0, timeout=240):
    process = subprocess.run(argv, cwd=ROOT, capture_output=True, timeout=timeout)
    (output / (name + ".stdout")).write_bytes(process.stdout)
    (output / (name + ".stderr")).write_bytes(process.stderr)
    require(process.returncode == expected, f"{name} exited {process.returncode}; see {output / (name + '.stderr')}")
    return {"argv": list(argv), "returncode": process.returncode}


@contextmanager
def isolated_runtime(output, parent, transcript):
    """Use a disposable image identity. The configured parent image is read-only."""
    owner = uuid.uuid4().hex
    tag = "opencti-p206-check:" + owner
    name = "opencti-p206-" + owner

    def docker(label, *argv, expected=0):
        transcript[label] = command(output, label, ["docker", *argv], expected=expected)
        return (output / (label + ".stdout")).read_text().strip()

    container = docker("runtime-create", "create", "--pull=never", "--network", "none", "--name", name,
                       "--label", "org.opencti.phase2-check=" + owner, "--entrypoint", "/bin/true", parent)
    image = None
    try:
        image = docker("runtime-snapshot", "commit", "--change", "LABEL org.opencti.phase2-check=" + owner,
                       container, tag)
    finally:
        docker("runtime-remove-builder", "container", "rm", container)

    try:
        require(image.startswith("sha256:") and image != parent, "could not create a private runtime identity")
        original = output / "original-runtime.tar"
        docker("runtime-save", "image", "save", "--output", str(original), tag)
        yield image, tag, original, docker
    finally:
        present = subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, timeout=15)
        if present.returncode == 0:
            docker("runtime-remove-validation-image", "image", "rm", tag)


def retain_corpus(store, output):
    """Ingest exact compact capture bytes before removing the disposable source tree."""
    source = output / "original-captures"
    source.mkdir()
    batch = Batch()
    catalog = {}
    campaign = "phase2-recovery-corpus"
    batch.add("campaign", [campaign], {"label": "Phase 2 retained recovery corpus"})
    for order, (name, (fixture, _)) in enumerate(LEGACY.items(), 1):
        original = shutil.copytree(CORPUS / name, source / name, symlinks=True)
        capture = Evidence(original)
        files = {path: capture.read(path) for path in capture.digests}
        files["SHA256SUMS.json"] = (original / "SHA256SUMS.json").read_bytes()
        catalog[name] = {path: sha256(data) for path, data in files.items()}
        key = [campaign, name, fixture, "original"]
        batch.add("run", key[:2], {"label": fixture, "order": order, "state": "retained", "totals": None})
        batch.add("test", [campaign, fixture], {"label": fixture})
        batch.add("attempt", key, {"label": fixture, "status": "inspection_only", "preservation": "inspection_only"})
        batch.artifact(key, files)
    store.commit("p206-original-corpus", batch.records, batch.objects)
    shutil.rmtree(source)
    require(not source.exists(), "disposable original capture paths survived deletion")
    return catalog


def verify_corpus(store, catalog, output, transcript):
    """Check the restored archives and manifests without reading the original capture trees."""
    rebuilt = output / "rehydrated-captures"
    for name, (_, verifier) in LEGACY.items():
        target = rebuilt / name
        for relative, digest in catalog[name].items():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(store.read_object(digest))
        if verifier:
            transcript[name] = command(output, name, [sys.executable, "-B", f"validation/phase0/legacy/{verifier}", str(target)])
    manifest = json.loads((rebuilt / "ft07-002/metadata/manifest.json").read_bytes())
    return {"archive_counts": {name: len(files) for name, files in catalog.items()},
            "shared_harness_roles": sorted(manifest),
            "filename_archive": verify_filename_archive(rebuilt / "ft17-001/capture/sealed"),
            "historical_execution": "inspection_only_native_linux_arm64_required"}


def verify_filename_archive(root):
    """Compare the stored FT17 object graph to its independent archived tree."""
    manifest = json.loads((root / "manifest.json").read_bytes())
    entries = manifest["entries"]
    found = {}
    with tarfile.open(root / "state.tar.gz") as archive:
        for member in archive:
            if member.name == "lab":
                continue
            name = member.name.removeprefix("lab/")
            require(name in entries and name not in found, "filename archive identity is absent or duplicated")
            data = {"mode": member.mode}
            if member.isfile():
                raw = archive.extractfile(member).read()
                digest = sha256(raw)
                require(gzip.decompress((root / "objects" / (digest + ".gz")).read_bytes()) == raw,
                        "filename archive and retained object bytes differ")
                data.update(kind="file", sha256=digest, bytes=len(raw))
            elif member.issym():
                data.update(kind="symlink", target=member.linkname)
            else:
                require(member.isdir(), "unexpected filename archive entry")
                data["kind"] = "directory"
            found[name] = data
    require(found == entries, "filename archive changed case, content, link targets or permissions")
    case = "fixtures/groups/Regression/FT17/Src/sample."
    require(found[case + "C"]["sha256"] != found[case + "c"]["sha256"], "case-distinct source identities collapsed")
    return {"entries": len(found), "case_distinct": True, "modes_and_links_verified": True}


def seed_tail(store, job):
    run = row_for(store, job)
    plan = run["docker_plan"]
    key = ["phase2-local-docker", job["id"], plan["test"], "original"]
    attempt = next(item for item in reversed(store.records()) if item["kind"] == "attempt" and item["key"] == key)
    inputs = archive_entries(store.read_object(plan["input_sha256"]))
    store.commit("p206-reviewed-options", [
        {**attempt, "version": attempt["version"] + 1,
         "data": {**attempt["data"], "resolved_options": file_bytes(inputs, "run.opt").decode()}},
        row("event", [*key, "verified-collection-reviewed"], {"sequence": 1, "raw_tag": job["result_tag"]}),
        row("annotation", ["p206-validation"], {"comment": "Validation annotation before review"}),
    ])
    tx = row("annotation", ["p206-validation"], {"comment": "Reviewed recovery control"})
    tx["version"] = 2
    return store.commit("p206-reviewed-annotation", [tx]), tx


def catalog_view(store, job):
    with service(store) as address:
        base = f"/v1/attempts/{job['attempt_id']}"
        view = {suffix: read_json(address, base + suffix) for suffix in ("", "/baseline", "/artifacts", "/preservation")}
        view["run"] = read_json(address, f"/v1/runs/{job['run_id']}")
        with build_opener(ProxyHandler({})).open(address + base + "/session-bundle", timeout=10) as response:
            kit = response.read()
    return view, kit


def recover(store, output, job, checkpoint, bundle_digest, review):
    expected = store.records()
    before = store.database.stat()
    database_digest = sha256(store.database.read_bytes())
    first_view = catalog_view(store, job)
    second_view = catalog_view(store, job)
    require(first_view == second_view and sha256(store.database.read_bytes()) == database_digest
            and store.database.stat().st_ino == before.st_ino,
            "cache-only server restart changed retained SQLite or its query results")

    backup = store.export(output / "authoritative-backup")
    require(not backup.database.exists() and not backup.journal_file(checkpoint["sequence"]).exists(),
            "backup must use the checkpoint and committed tail, independently of SQLite")
    store.database.unlink()
    require(not store.database.exists(), "original SQLite projection was not deleted")
    restored = Store(shutil.copytree(backup.root, output / "restored-state"))
    require(restored.recover() == review[0] and restored.records() == expected, "full restoration changed exact records")
    require(restored.commit("p206-reviewed-annotation", [review[1]]) == review[0] and restored.records() == expected,
            "an acknowledged transaction duplicated records")
    third_view, kit = catalog_view(restored, job)
    require((third_view, kit) == first_view and sha256(kit) == bundle_digest and restored.read_object(bundle_digest) == kit,
            "restored catalog, bundle or session pin differs")
    failures = []
    for fault in ("missing-tail", "corrupt-session-object"):
        bad = Store(shutil.copytree(backup.root, output / fault))
        if fault == "missing-tail":
            bad.journal_file(review[0]).unlink()
        else:
            bad.object_file(bundle_digest).write_bytes(b"invalid session object")
        try:
            bad.recover()
        except StoreError:
            require(not bad.database.exists(), "blocked recovery published a derived projection")
            failures.append(fault)
        else:
            raise RuntimeError(f"equivalent recovery incorrectly accepted {fault}")
    path = output / "restored-replay.zip"
    path.write_bytes(kit)
    return restored, path, {"cache_only_sqlite_sha256": database_digest, "committed_sequence": review[0],
                            "checkpoint": checkpoint, "exact_records_sha256": sha256(canonical(expected)),
                            "records": len(expected), "rejected": failures, "capsule_sha256": bundle_digest}


def gate(output, image, transcript):
    store = Store.create(output / "state")
    import_phase0(store)
    corpus = retain_corpus(store, output)
    checkpoint = store.checkpoint()
    with isolated_runtime(output, image, transcript) as (worker, tag, runtime, docker):
        job, source, settings, headers = capture_case(output, store, worker)
        original = row_for(store, job)
        artifact = verify_dashboard(output, store, job, settings, headers)
        review = seed_tail(store, job)
        relocated = output / "relocated"
        relocated.mkdir()
        source_hash = digest(source)
        source.rename(relocated / source.name)
        runtime_hash = digest(runtime)
        moved_runtime = runtime.rename(relocated / runtime.name)
        require(not source.exists() and not runtime.exists(), "original source or toolchain backing still exists")
        docker("runtime-unload", "image", "rm", tag)
        docker("runtime-absent", "image", "inspect", worker, expected=1)
        require(not original["docker_dispatch"]["cleanup_pending"], "original worker cleanup was still pending")
        docker("original-execution-container-absent", "container", "inspect",
               original["docker_dispatch"]["container_id"], expected=1)
        restored, bundle, recovery = recover(store, output, job, checkpoint, artifact["original_hash"], review)

        negative = command(output, "replay-with-missing-runtime",
                           [str(ROOT / "tools/cti-session"), "--state-dir", str(output / "missing-runtime-session"),
                            "open", "--bundle", str(bundle), "--no-attach", "--json"], expected=2)
        require(b"Pinned image unavailable" in (output / "replay-with-missing-runtime.stderr").read_bytes(),
                "missing runtime control did not report the pinned prerequisite")
        require(digest(moved_runtime) == runtime_hash, "runtime archive changed while relocating")
        docker("runtime-reload", "image", "load", "-i", str(moved_runtime))
        require(docker("runtime-restored-id", "image", "inspect", "--format", "{{.Id}}", tag) == worker,
                "reload did not provision the original immutable runtime")
        replay = standalone(bundle, output / "restored-sessions")
        corpus_result = verify_corpus(restored, corpus, output, transcript)
        require(digest(relocated / source.name) == source_hash and digest(moved_runtime) == runtime_hash,
                "archive-only replay changed retained source or runtime bytes")
        require(row_for(restored, job)["docker_job"]["result_tag"] == "DiffPgmOut", "private edits rewrote the original verdict")
        return {"browser": artifact, "recovery": recovery, "standalone": replay, "corpus": corpus_result,
                "runtime": {"id": worker, "sha256": runtime_hash, "bytes": moved_runtime.stat().st_size},
                "missing_runtime": negative}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="immutable ID of the native Open64 and Test Manager runtime")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep destructive acceptance state outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    capability = worker.preflight(uuid.uuid4().hex)
    before = inventory()
    transcript = {}
    protected = {name: digest(CORPUS / name / "SHA256SUMS.json") for name in LEGACY}
    for milestone in ("01", "02", "03", "04"):
        transcript["p2-" + milestone] = command(output, "p2-" + milestone, [
            sys.executable, "-B", f"validation/phase2/check_p2_{milestone}.py",
            "--image", args.image, "--output", str(output / ("p2-" + milestone)),
        ])
        print("Passed P2-" + milestone, flush=True)
    result = gate(output, args.image, transcript)
    require(inventory() == before, "disposable acceptance changed the original Docker inventory")
    require(protected == {name: digest(CORPUS / name / "SHA256SUMS.json") for name in LEGACY},
            "original capture indexes changed")
    for name in LEGACY:
        capture = Evidence(CORPUS / name)
        for path in capture.digests:
            capture.read(path)
    summary = {
        "schema": "opencti.phase2-acceptance/v1",
        "status": "pass_for_local_linux_amd64_scope",
        "implementation": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "runner_sha256": digest(Path(__file__)),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "host": platform.platform(),
        "worker": {"platform": "linux/amd64", "image": args.image, "compiler": capability},
        "commands": transcript, "checks": result, "original_capture_indexes": protected,
        "coverage": ["P2-01", "P2-02", "P2-03", "P2-04", "P2-05", "P2-06", "RCV-01", "RCV-02", "RCV-03", "API-01", "API-03"],
        "review": "pending_recorded_scope_approval",
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(output / "summary.json")


if __name__ == "__main__":
    main()
