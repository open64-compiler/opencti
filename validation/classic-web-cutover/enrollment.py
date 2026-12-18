"""Follow a Git enrollment through real native resolution and both catalog views."""
import json
from pathlib import Path
import os
import runpy
from secrets import token_urlsafe
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.config import ResourcePolicy
from cti.native_catalog import resolve_plan
from cti.serve import make_server
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical

DEMO = runpy.run_path(str(ROOT / "tools/add-test-demo"))


def check(root):
    service, _, _ = DEMO["create_demo"](root / "suite")
    config = root / "private.json"
    atomic_write(config, canonical({"checkout": str(service.checkout), "drafts": str(service.drafts),
                                    "state": str(service.root), "client_token": token_urlsafe(32)}), mode=0o600)
    pristine = Store.create(root / "pristine")
    snapshot = pristine.records()
    with make_server(0, pristine.root, adoption_config=config, legacy_url="https://classic.example.test") as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            identifier = subprocess.check_output(["node", HERE / "enrollment.cjs", origin, "create"],
                                                 text=True, timeout=60).strip()
        finally:
            server.shutdown()
            thread.join()
    assert pristine.records() == snapshot
    review = service.review(identifier)
    assert review["state"] == "ready" and review["enrollment"]["author"] == "Test author"
    test = DEMO["ENROLLED_TEST"]
    entries = {"groups/" + path.removeprefix("cti_groups/"): Entry(0o644, data)
               for path, data in DEMO["BASE_FILES"].items()}
    entries["run.opt"] = Entry(0o644, b"export SELECTIONS=Regression/Hello\nexport CC=/usr/bin/gcc\n"
                                     b"export DATA_MODE=\nexport DATA_MODE_CHECK=false\nexport OPT_LEVEL=0\n")
    suite = {"schema": "opencti.regression-suite/v1", "unit": DEMO["UNIT"],
             "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
             "cases": {"hello.c": {"allow_overrides": True}}}
    entries["regression-suite.json"] = Entry(0o644, canonical(suite))
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}",
                                     os.getenv("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")], text=True).strip()

    # The same case and bytes in a manually registered plan do not qualify the Git review.
    for linked in (False, True):
        store = Store.create(root / ("linked" if linked else "manual"))
        base = entries if linked else service.overlay(identifier, entries)
        plan = resolve_plan(store, pack(base), image, native_only=True, resource_policy=ResourcePolicy({}),
                            generation=(service, identifier) if linked else None)
        assert [row["id"] for row in plan["tests"]] == [test]
        packet = archive_entries(store.read_object(plan["inputs_sha256"]))
        assert b'OPT_LEVEL="0"' in packet["groups/Regression/Hello/Src/hello.tmconfig"].data
        assert packet["groups/Regression/Hello/Masters/hello.out"].data == b"Hello, OpenCTI!\n"
        presets = []
        if linked:
            # An older unlinked plan with the same test and compiler wins the
            # default preset. The review must select its own named preset.
            resolve_plan(store, pack(service.overlay(identifier, entries)), image,
                         native_only=True, resource_policy=ResourcePolicy({}))
            presets.append("Reviewed=" + plan["id"])
        snapshot = store.records()
        with make_server(0, store.root, adoption_config=config, enable_launcher=True, launch_presets=presets) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_address[1]}"
                subprocess.run(["node", HERE / "enrollment.cjs", origin, identifier, test, str(linked)],
                               check=True, timeout=60)
            finally:
                server.shutdown()
                thread.join()
        assert store.records() == snapshot
    assert service.review(identifier)["state"] == "ready"
    assert all((service.checkout / path).read_bytes() == original for path, original in DEMO["BASE_FILES"].items())
    assert not (service.checkout / "cti_groups/Regression/Hello").exists()
    return {"enrolled": test, "resolved_native_arm64": True, "matching_test_without_generation_rejected": True,
            "direct_form_source_settings_and_master_staged": True, "all_tests_and_submit_tests": True,
            "named_preset_selected_and_stale_link_blocked": True,
            "preview_invalidated_after_edit": True, "authenticated_upload_above_4_kib": True,
            "no_submission_on_navigation": True, "original_checkout_and_results_unchanged": True}


if __name__ == "__main__":
    with TemporaryDirectory(prefix="opencti-enrollment-") as folder:
        print(json.dumps(check(Path(folder).resolve()), indent=2))
