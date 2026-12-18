"""Prove Git source enrollment, offline resolution and Docker failure replay in isolated copies."""

import json
import os
from pathlib import Path
import runpy
from secrets import token_urlsafe
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adoption import git, load_config
from cti.catalog import Catalog
from cti.config import ResourcePolicy
from cti.ingest import archive_files
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical, sha256

PROGRESS = runpy.run_path(str(ROOT / "validation/run-progress/check.py"))
PLATFORM = "linux/arm64"


def regression():
    unit = PROGRESS["UNIT"]
    case = unit + "/a_failure.c"
    return case, f"cti_groups/{unit}/Src/a_failure.c", archive_entries(PROGRESS["packet"]()), \
        f"groups/{unit}/Masters/a_failure.out", {"compile": 0, "run": 0, "compare": 1}


def benchmark():
    # A small operator-owned make harness exercises the Perf contract without a licensed suite.
    unit = "Perf/Sum"
    expected = f"groups/{unit}/Src/expected.ref"
    files = {
        "run.opt": "export SELECTIONS=Perf/Sum\nexport RUN_TESTS=true\n",
        "groups/Perf/tmconfig": "CHILDREN=Sum\nUNIT_DRIVER=application.pl\nMAKEWRAPPER=Makefile.perf\n",
        f"groups/{unit}/Src/Makefile.perf": (
            "compile:\n\t/usr/bin/python3 -m py_compile bench.py\n"
            "validate:\n\t/usr/bin/python3 bench.py > actual.out\n"
            "\tdiff -u expected.ref actual.out > compare.results || test $$? = 1\n"
        ),
        f"groups/{unit}/Src/bench.py": (
            "from time import perf_counter_ns\n"
            "start = perf_counter_ns()\n"
            "print(sum(range(100)))\n"
            "with open('elapsed.ns', 'w') as log:\n"
            "    print(perf_counter_ns() - start, file=log)\n"
        ),
        expected: "4951\n",
    }
    return unit, "cti_groups/Perf", {key: Entry(0o644, data.encode()) for key, data in files.items()}, \
        expected, {"compile": 0, "run": 1}


def replay(root, bundle, phases):
    saved = root / "bundle.zip"
    saved.write_bytes(bundle)
    cli = [ROOT / "tools/cti-session", "--state-dir", root / "sessions"]
    session = json.loads(subprocess.check_output([*cli, "open", "--bundle", saved, "--json", "--no-attach"],
                                                cwd=ROOT, timeout=90))
    sid = session["session_id"]
    try:
        assert session["readiness"]["replay_ready"]
        for phase, expected in phases.items():
            result = subprocess.run([*cli, "phase", sid, phase], cwd=ROOT, timeout=60, capture_output=True)
            assert result.returncode == expected, (phase, result.returncode, result.stdout, result.stderr)
    finally:
        subprocess.run([*cli, "remove", sid], cwd=ROOT, check=True, timeout=60, capture_output=True)


def exercise(root, fixture, tag):
    case, source, entries, master, phases = fixture()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", tag], text=True).split()
    assert platform == PLATFORM
    root.mkdir()
    checkout = root / "suite"
    checkout.mkdir()
    paths = {name: checkout / ("cti_" + name) for name in entries if name.startswith("groups/")}
    for name, target in paths.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(entries[name].data)
    git(checkout, "init", "-q")
    git(checkout, "add", "--", "cti_groups")
    git(checkout, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "original")
    drafts = root / "drafts"
    drafts.mkdir(mode=0o700)
    config = root / "adoption.json"
    atomic_write(config, canonical({"checkout": str(checkout), "drafts": str(drafts),
                                    "state": str(root / "git-state"), "client_token": token_urlsafe(32)}))
    service, _ = load_config(config)
    revision = service.head()
    review = service.repositories.preview("default", "HEAD", revision, source, "")
    assert review["tests"] == [case], review
    identifier = review["id"]
    service.repositories.enroll(identifier, [case])
    # Deliberately change the working tree and remove Git entirely before planning.
    paths[master].write_bytes(b"changed master\n")
    shutil.rmtree(checkout)
    # Reopen from disk just as a new native_catalog process would.
    service, _ = load_config(config, offline=True)
    assert not checkout.exists()
    worker = pack({key: data for key, data in entries.items() if key not in paths})
    store = Store.create(root / "store")
    late = ("TESTS=a_failure.c",) if fixture is regression else ()
    plan = resolve_plan(store, worker, image, late=late, source_review=(service, identifier),
                        resource_policy=ResourcePolicy({"local-docker": {"platform": platform}}))
    provenance = plan["git_source"]
    assert (provenance["repository"], provenance["path"], provenance["revision"], provenance["review"]) == (
        "default", source, revision, identifier)
    assert provenance["files_sha256"] == sha256(canonical(service.repositories.review(identifier)["files"]))
    # The retained plan and attempt must stand alone even without the enrollment cache.
    shutil.rmtree(service.root)
    prepared = prepare(store, plan["id"])
    attempt, = execute(store, prepared["run_key"])["attempts"]
    assert attempt["tag"] == "DiffPgmOut", attempt
    aid = attempt["id"]
    before = Catalog(store)
    snapshot = before.manifests[aid]
    spec, bundle = before.replay.bundle(aid, before.portable[aid])
    roles = spec["capture_files"]
    assert roles["plan.json"] == plan["id"]
    assert json.loads(store.read_object(roles["plan.json"]))["git_source"] == provenance
    assert archive_entries(store.read_object(roles["inputs.tar"]))[master].data == entries[master].data
    if fixture is regression:
        assert roles["expected.out"] == sha256(entries[master].data)
    else:
        outputs = archive_files(store.read_object(roles["results.tar"]))
        assert int(outputs[f"work/{case}/elapsed.ns"]) > 0
        assert b"-4951" in outputs[f"work/{case}/compare.results"]
        assert b"+4950" in outputs[f"work/{case}/compare.results"]
    replay(root, bundle, phases)
    rerun = prepare(store, plan["id"], rerun_of=prepared["run_key"])
    second, = execute(store, rerun["run_key"])["attempts"]
    assert second["id"] != aid and second["tag"] == "DiffPgmOut"
    after = Catalog(store)
    assert after.items["run"][rerun["run_id"]]["rerun_of"] == prepared["run_id"]
    assert after.manifests[aid] == snapshot
    assert after.items["attempt"][aid] == before.items["attempt"][aid]
    assert after.portable[aid] == before.portable[aid]
    assert after.portable[second["id"]][2]["inputs.tar"] == roles["inputs.tar"]
    return {"test": case, "replay": phases, "independent_rerun": second["tag"], "git_provenance": True,
            "original_evidence_unchanged": True, "cold_resolution_without_checkout": True, "replayed_without_cache": True}


def main():
    with TemporaryDirectory(prefix="cti-source-replay-", dir="/private/tmp" if Path("/private/tmp").is_dir() else None) as tmp:
        root = Path(tmp).resolve()
        results = {"platform": PLATFORM}
        for fixture, env, image in ((regression, "CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression"),
                                    (benchmark, "CTI_BENCHMARK_IMAGE", "opencti:cutover-local")):
            results[fixture.__name__] = exercise(root / fixture.__name__, fixture, os.environ.get(env, image))
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
