"""Enroll in Add tests, resolve the selected Git revision and submit to isolated local Docker."""

import json
import os
from pathlib import Path
from secrets import token_urlsafe
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time

from source_replay import (PLATFORM, Catalog, ResourcePolicy, Store, archive_entries, atomic_write,
                           canonical, git, load_config, pack, regression, resolve_plan, sha256)
from cti.serve import make_server


def main(root):
    case, source, entries, master, _ = regression()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}",
         os.environ.get("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")], text=True).split()
    assert platform == PLATFORM
    checkout, drafts, config = root / "site", root / "drafts", root / "git.json"
    drafts.mkdir(mode=0o700)
    git(root, "init", "-q", "site")
    worker = {}
    for name, entry in entries.items():
        if not name.startswith("groups/"):
            worker[name] = entry
            continue
        path = checkout / ("cti_" + name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.data)
    author = ("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid")
    git(checkout, "add", "cti_groups")
    git(checkout, *author, "commit", "-qm", "Initial suite")
    atomic_write(config, canonical({"checkout": str(checkout), "drafts": str(drafts),
                                    "state": str(root / "git-state"), "client_token": token_urlsafe(32)}))
    service, _ = load_config(config)
    revision = service.head()
    store = Store.create(root / "results")
    with make_server(0, store.root, adoption_config=config, enable_launcher=True) as server:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cmd = ["node", Path(__file__).with_suffix(".cjs"), origin, case, source, image, revision]
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as browser:
                try:
                    deadline = time.monotonic() + 60
                    while not (active := service.repositories.active()):
                        if browser.poll() is not None or time.monotonic() >= deadline:
                            raise AssertionError("Browser did not enroll a case")
                        time.sleep(0.1)
                    assert list(active) == [case] and active[case]["revision"] == revision
                    assert not store.records()
                    # A new HEAD would make this case pass. The operator must register the reviewed inputs.
                    (checkout / ("cti_" + master)).write_bytes(b"actual\n")
                    git(checkout, *author, "commit", "-qam", "Changed master after review")
                    assert service.head() != revision
                    review = active[case]["review"]
                    plan = resolve_plan(store, pack(worker), image, late=("TESTS=a_failure.c",),
                                        source_review=(service, review),
                                        resource_policy=ResourcePolicy({"local-docker": {"platform": platform}}))
                    output, _ = browser.communicate(timeout=100)
                    assert browser.returncode == 0, output
                finally:
                    if browser.poll() is None:
                        browser.kill()
        finally:
            server.shutdown()
            thread.join()

    receipt = json.loads(output)
    assert receipt["source_review"] == review
    catalog = Catalog(store)
    attempt, = catalog.items["attempt"].values()
    assert attempt["raw_tag"] == "DiffPgmOut" and attempt["run_id"] == receipt["run"]
    assert attempt["baseline_id"] == "native-master:" + sha256(entries[master].data)
    roles = catalog.portable[receipt["attempt"]][2]
    submitted = json.loads(store.read_object(roles["plan.json"]))
    assert submitted["launch_parent_plan"] == plan["id"]
    assert submitted["git_source"] == plan["git_source"]
    assert submitted["git_source"]["revision"] == revision
    assert submitted["git_source"]["review"] == review
    assert submitted["git_source"]["path"] == source
    assert roles["inputs.tar"] == plan["inputs_sha256"]
    actual = archive_entries(store.read_object(roles["inputs.tar"]))
    for name in ("groups/" + source.removeprefix("cti_groups/"), master):
        assert actual[name] == entries[name]
    assert (checkout / ("cti_" + master)).read_bytes() == b"actual\n"
    return {"platform": platform, "test": case, "add_tests": True, "submit_tests": True, "git_binding": True,
            "run_matrix": True, "run_progress": attempt["raw_tag"], "submitted_plan_retained_provenance": True,
            "original_master_used_after_head_changed": True}


if __name__ == "__main__":
    with TemporaryDirectory(prefix="cti-git-submit-", dir="/private/tmp" if Path("/private/tmp").is_dir() else None) as tmp:
        print(json.dumps(main(Path(tmp).resolve()), indent=2))
