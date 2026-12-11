"""Exercise baseline staging and old/new comparisons in disposable Git and Docker."""

import json
import os
from pathlib import Path
import runpy
from secrets import token_urlsafe
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.adoption import Adoption, git
from cti.catalog import Catalog
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical, sha256

RERUN = runpy.run_path(str(ROOT / "validation/classic-native-rerun/check.py"))
UNIT, PROGRESS = RERUN["UNIT"], RERUN["PROGRESS"]
SOURCE = f"cti_groups/{UNIT}/Src/a_failure.c"
MASTER = f"cti_groups/{UNIT}/Masters/a_failure.out"
ACTUAL = b"actual\n"


def repository(root, entries):
    checkout = root / "suites"
    checkout.mkdir()
    git(checkout, "init", "-q")
    for name, entry in entries.items():
        if not name.startswith("groups/") or entry.data is None:
            continue
        path = checkout / ("cti_groups/" + name.removeprefix("groups/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.data)
        path.chmod(entry.mode)
    git(checkout, "add", "--", "cti_groups")
    git(checkout, "-c", "user.name=OpenCTI Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "Initial suite and baseline")
    return checkout


def attempt(store, plan, key, *, rerun_of=None):
    prepared = prepare(store, plan["id"], key, rerun_of=rerun_of)
    item, = execute(store, prepared["run_key"])["attempts"]
    return item


def filtered_packet(entries):
    files = dict(entries)
    profile = json.loads(entries["regression-suite.json"].data)
    profile["cases"]["a_failure.c"]["output_filters"] = ["promote-filter"]
    files["regression-suite.json"] = Entry(0o644, canonical(profile))
    files[f"groups/{UNIT}/Src/promote-filter"] = Entry(0o755, b"#!/bin/sh\nprintf 'filtered output\\n'\n")
    return pack(files)


def run_browser(server, env, case_ids, paths):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        result = subprocess.run(["node", str(HERE / "browser.cjs"), origin, *case_ids, *map(str, paths)],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=90)
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout)
    finally:
        server.shutdown()
        thread.join()


def main():
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}",
         os.environ.get("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")], text=True,
    ).split()
    assert platform == "linux/arm64"
    env = dict(os.environ)
    if Path(PROGRESS["DEFAULT_CHROME"]).is_file():
        env.setdefault("CTI_CHROME_PATH", PROGRESS["DEFAULT_CHROME"])
    assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium browser"
    with TemporaryDirectory(prefix="opencti-classic-promote-") as directory:
        root = Path(directory).resolve()
        store = Store.create(root / "store")
        packet = PROGRESS["packet"]()
        entries = archive_entries(packet)
        checkout = repository(root, entries)
        state, drafts, config = root / "adoption", root / "drafts", root / "config.json"
        drafts.mkdir(mode=0o700)
        atomic_write(config, canonical({"checkout": str(checkout), "state": str(state), "drafts": str(drafts),
                                        "client_token": token_urlsafe(32)}), mode=0o600)
        service = Adoption(checkout, state, drafts)
        revision = service.head()
        original_plan = resolve_plan(store, packet, image, late=("TESTS=a_failure.c",), native_only=True)
        original = attempt(store, original_plan, "before")
        assert original["tag"] == "DiffPgmOut"
        filtered_plan = resolve_plan(store, filtered_packet(entries), image, late=("TESTS=a_failure.c",), native_only=True)
        filtered = attempt(store, filtered_plan, "filtered-control")
        assert filtered["tag"] == "DiffPgmOut"
        evidence = Catalog(store).manifests[original["id"]]
        schedule, failures, archive, case_ids, master = RERUN["classic_fixture"](root, entries, actual=ACTUAL,
                                                                             filtered_control=True)
        archive_snapshot = {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()}
        bindings = tuple(f"demo={case}={original['id']}" for case in case_ids[:-1])
        bindings += (f"demo={case_ids[-1]}={filtered['id']}",)
        registers = {"enable_launcher": True, "adoption_config": config,
                     "classic_schedules": (f"demo={schedule}",), "classic_failures": (f"demo={failures}",),
                     "classic_details": (f"demo={archive}",), "classic_rerun": bindings}
        with make_server(0, store.root, **registers) as disabled:
            assert disabled.resolver(f"/v1/classic-details/demo/{case_ids[0]}/baseline-promotion", "", {}) is None
        prior_head = (store.root / "head.json").read_bytes()
        with make_server(0, store.root, enable_classic_promotion=True, **registers) as server:
            result = run_browser(server, env, case_ids,
                                 (state, checkout / SOURCE, checkout / MASTER, sha256(master), sha256(ACTUAL)))
        assert (store.root / "head.json").read_bytes() == prior_head
        plan_id = result.pop("plan")
        assert service.head() == revision and git(checkout, "status", "--porcelain") == b""
        assert (checkout / MASTER).read_bytes() == master
        assert (service.select(plan_id) / MASTER).read_bytes() == ACTUAL
        promoted_plan = resolve_plan(store, packet, image, late=("TESTS=a_failure.c",), native_only=True,
                                     generation=(service, plan_id))
        assert promoted_plan["id"] != original_plan["id"]
        promoted = attempt(store, promoted_plan, "after")
        reopened = attempt(store, original_plan, "reopened", rerun_of="before")
        assert promoted["tag"] == "SuccessExec" and reopened["tag"] == "DiffPgmOut"
        snapshots = Catalog(store)
        assert snapshots.manifests[original["id"]] == evidence
        assert all(path.read_bytes() == raw for path, raw in archive_snapshot.items())
        for item, expected in ((original, master), (reopened, master), (promoted, ACTUAL)):
            assert snapshots.items["attempt"][item["id"]]["baseline_id"] == "native-master:" + sha256(expected)
            assert store.read_object(sha256(expected)) == expected
        service.rollback(plan_id)
        assert service.review(plan_id)["state"] == "aborted"
        assert (checkout / MASTER).read_bytes() == master
        independent = attempt(store, promoted_plan, "pinned-after-withdrawal", rerun_of="after")
        assert independent["tag"] == "SuccessExec"
        print(json.dumps({**result, "platform": platform, "opt_in_required": True,
                          "git_head_and_checkout_unchanged": True, "promotion_did_not_write_results": True,
                          "archive_and_original_manifest_unchanged": True,
                          "new_plan_passed_with_promoted_master": True, "original_plan_reproduced_mismatch": True,
                          "pinned_new_plan_survived_withdrawal": True}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
