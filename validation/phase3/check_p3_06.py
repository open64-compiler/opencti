"""Check reviewed Git adoption, interruption recovery, and actual HTTP intent rules."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti import adoption
from cti.api import APIError
from cti.snapshots import Entry
from cti.serve import make_server
from cti.store import Store, canonical, sha256
from validation.phase2.check_p2_01 import request
from validation.phase2.check_p2_03 import require
from validation.phase3.check_p3_02 import write

TOKEN = "p3-adoption-validation-local-client-token"
BOUNDARIES = ("before_first_write", "after_source", "after_master", "after_settings", "after_parent_enrollment",
              "before_ready", "after_ready", "before_ack")
KILL_APPLY = """
import os, signal, sys
from pathlib import Path
from cti import adoption
root, plan, boundary = sys.argv[1:]
base = Path(root)
service = adoption.Adoption(base/'repo', base/'adoption', base/'drafts')
def interrupt(name):
    if name == boundary:
        os.kill(os.getpid(), signal.SIGKILL)
adoption.boundary = interrupt
service.apply(plan)
"""


def fixture(output):
    output.mkdir(mode=0o700)
    repo = output / "repo"
    repo.mkdir()
    adoption.git(repo, "init", "-q")
    original = {"sentinel": b"unrelated\n", "cti_groups/Regression/tmconfig": b"CHILDREN=Old\n",
                "cti_groups/Regression/Old/Masters/answer.out": b"approved original\n",
                "cti_groups/Applications/tmconfig": b"CHILDREN=Old\n",
                "cti_groups/ScriptSuites/tmconfig": b"CHILDREN=Old\n"}
    for name, raw in original.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    adoption.git(repo, "add", "--", ".")
    adoption.git(repo, "-c", "user.name=OpenCTI control", "-c", "user.email=control@example.invalid",
                 "commit", "-qm", "Disposable Git fixture")
    drafts = output / "drafts"
    drafts.mkdir(mode=0o700)
    service = adoption.Adoption(repo, output / "adoption", drafts)
    return service, original


def draft(service, preset, family, name):
    group = adoption.FAMILY[family]
    src = f"cti_groups/{group}/{name}"
    contents = {"regression": ("answer.c", b"int main(void) { return 0; }\n", 0o644),
                "application": ("Makefile.CTI", b"compile:\n\ttrue\nvalidate:\n\ttouch compare.results\n", 0o644),
                "script": ("invoker.sh", b"#!/bin/sh\nexit 0\n", 0o755)}
    source, body, mode = contents[family]
    def record(role, path, data, mode=0o644, before=None):
        return {"role": role, "path": path, "before_sha256": before, "mode": mode,
                "content_base64": base64.b64encode(data).decode()}
    parent = f"cti_groups/{group}/tmconfig"
    value = {"backend": "git", "family": family, "unit": group + "/" + name, "base_revision": service.head(),
             "changes": [record("source", src + "/Src/" + source, body, mode),
                         record("master", src + "/Masters/answer.out", b"reviewed master\n"),
                         record("settings", src + "/tmconfig", b"RUN_TESTS=true\n"),
                         record("parent_enrollment", parent, f"CHILDREN=Old {name}\n".encode(),
                                before=sha256((service.checkout / parent).read_bytes()))]}
    path = service.drafts / (preset + ".json")
    path.write_bytes(canonical(value))
    path.chmod(0o600)
    return value


def snapshots(root):
    return {str(path.relative_to(root)): sha256(path.read_bytes()) for path in root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(root).parts}


def exception(code, operation, *args):
    try:
        operation(*args)
    except APIError as exc:
        require(exc.code == code, f"expected {code}, got {exc.code}: {exc}")
        return exc.code
    raise RuntimeError(f"the {code} control unexpectedly succeeded")


@contextmanager
def http_server(output, service, store):
    config = output / "service.json"
    config.write_bytes(canonical({"checkout": str(service.checkout), "state": str(service.root),
                                  "drafts": str(service.drafts), "client_token": TOKEN}))
    config.chmod(0o600)
    with make_server(0, store.root, adoption_config=config) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", server.intent_policy
        finally:
            server.shutdown()
            thread.join()


def check_http(output, service):
    # Use a private service and real network requests so route policy runs before any caller code.
    store = Store.create(output / "results")
    approved = draft(service, "http", "script", "HTTP")
    observation = []
    with http_server(output, service, store) as (url, policy):
        browser = {"Authorization": "Bearer " + policy.browser_token, "Origin": url,
                   "X-CTI-Intent": policy.browser_intent}
        client = {"Authorization": "Bearer " + TOKEN}
        preview = "/v1/adoption-plans"
        before = snapshots(service.root)
        unreviewed = preview + "/" + "0" * 64
        paths = [(preview, {"draft": "http"}), (unreviewed + "/apply", None), (unreviewed + "/rollback", None)]
        for path, body in paths:
            for method, headers, expected in (("POST", {}, 401), ("POST", {**browser, "Origin": "https://foreign.invalid"}, 403),
                                                ("POST", {**browser, "X-CTI-Intent": "forged"}, 403),
                                                ("GET", {"Sec-Purpose": "prefetch"}, 405), ("HEAD", {}, 405)):
                status, _ = request(url, method, path, body if method == "POST" else None, headers)
                require(status == expected, f"{method} {path} gave {status}")
                observation.append([method, path.replace("0" * 64, "unreviewed-id"), status])
        require(before == snapshots(service.root) and not store.records(), "denied request changed the adoption/results state")
        status, payload = request(url, "POST", preview, {"draft": "http"}, client)
        require(status == 200 and len(payload["data"]["changes"]) == len(approved["changes"]), str(payload))
        plan_id = payload["data"]["id"]
        before = snapshots(service.root)
        path = preview + "/" + plan_id + "/apply"
        for method in ("GET", "HEAD"):
            require(request(url, method, path, headers=browser)[0] == 405, "approved review applied on navigation")
        require(before == snapshots(service.root), "navigation changed reviewed plan state")
        status, payload = request(url, "POST", path, headers=browser)
        require(status == 200 and payload["data"]["state"] == "ready", str(payload))
        require(service.select(plan_id).exists(), "deliberate browser apply failed")
        rollback = preview + "/" + plan_id + "/rollback"
        before = snapshots(service.root)
        for method in ("GET", "HEAD"):
            require(request(url, method, rollback, headers=browser)[0] == 405, "navigation withdrew a ready generation")
        require(before == snapshots(service.root), "navigation changed the ready generation")
        status, payload = request(url, "POST", rollback, headers=client)
        require(status == 200 and payload["data"]["state"] == "aborted", str(payload))
        exception("generation_unavailable", service.select, plan_id)
    return observation


def verify_generation(service, draft_value, plan_id):
    active = snapshots(service.checkout)
    expected = {**active, **{change["path"]: sha256(base64.b64decode(change["content_base64"]))
                              for change in draft_value["changes"]}}
    staging = service.select(plan_id)
    require(snapshots(staging) == expected, "a mixed or modified generation is discoverable")
    return staging


def check_recovery(output, service):
    result = {}
    for index, boundary in enumerate(BOUNDARIES):
        name = f"Recovery{index}"
        value = draft(service, name, "regression", name)
        plan_id = service.preview({"draft": name})["id"]
        require(exception("generation_unavailable", service.select, plan_id), "preview published a generation")
        child = subprocess.run([sys.executable, "-B", "-c", KILL_APPLY, str(output), plan_id, boundary], timeout=120)
        require(child.returncode == -signal.SIGKILL, f"crash boundary {boundary} not reached")
        if boundary in ("after_ready", "before_ack"):
            verify_generation(service, value, plan_id)
        else:
            exception("generation_unavailable", service.select, plan_id)

        def observe():
            try:
                return str(verify_generation(service, value, plan_id))
            except APIError as exc:
                require(exc.code == "generation_unavailable", str(exc))
                return "previous-generation"
        with ThreadPoolExecutor(max_workers=4) as pool:
            readers = [pool.submit(observe) for _ in range(3)]
            writer = pool.submit(service.apply, plan_id)
            require(writer.result()["state"] == "ready", "restart failed to finish reviewed changes")
            observations = [reader.result() for reader in readers]
        staging = verify_generation(service, value, plan_id)
        require(service.apply(plan_id) == writer.result(), "apply retry changed the ready reference")
        result[boundary] = {"result": "recovered_exactly_once", "observations": observations, "plan_id": plan_id}
        service.rollback(plan_id)
        exception("generation_unavailable", service.select, plan_id)
        require((staging / "sentinel").read_bytes() == b"unrelated\n", "rollback changed an unrelated file")
    return result


def verify(output):
    service, originals = fixture(output)
    before = snapshots(service.checkout)
    results = {"authority": "git", "API-01/API-03": check_http(output, service), "ADP-02": check_recovery(output, service)}
    for family in ("regression", "application", "script"):
        value = draft(service, family, family, "New")
        plan = service.preview({"draft": family})
        exception("generation_unavailable", service.select, plan["id"])
        require(snapshots(service.checkout) == before, "preview wrote into the active checkout")
        service.apply(plan["id"])
        verify_generation(service, value, plan["id"])
        old_path = "groups/" + value["changes"][-1]["path"].removeprefix("cti_groups/")
        baseline_packet = {old_path: Entry(0o644, originals[value["changes"][-1]["path"]])}
        overlay = service.overlay(plan["id"], baseline_packet)
        require(len(overlay) == len(value["changes"]) and b"New" in overlay[old_path].data,
                "explicit discovery could not see all approved files")
        exception("precondition_changed", service.overlay, plan["id"], {old_path: Entry(0o644, b"unreviewed")})
        results[family] = plan["id"]
    name = "edited"
    value = draft(service, name, "regression", "Edited")
    plan_id = service.preview({"draft": name})["id"]
    paths = service.paths(plan_id)
    rel = value["changes"][-1]["path"]
    active = service.checkout / rel
    active.write_bytes(b"intervening edit\n")
    exception("precondition_changed", service.apply, plan_id)
    require(active.read_bytes() == b"intervening edit\n", "review force-overwrote a local edit")
    active.write_bytes(originals[rel])
    child = subprocess.run([sys.executable, "-B", "-c", KILL_APPLY, str(output), plan_id, "after_master"], timeout=120)
    require(child.returncode == -signal.SIGKILL, "staging conflict control did not reach its boundary")
    first = paths[2] / value["changes"][0]["path"]
    first.write_bytes(b"intervening staging edit\n")
    exception("staging_conflict", service.apply, plan_id)
    exception("staging_conflict", service.rollback, plan_id)
    require(first.read_bytes() == b"intervening staging edit\n", "recovery destroyed a staging edit")
    paths[1].replace(paths[1].with_suffix(".saved"))
    exception("adoption_metadata_unavailable", service.apply, plan_id)
    paths[1].write_bytes(b"corrupt journal\n")
    exception("adoption_metadata_unavailable", service.apply, plan_id)
    paths[1].with_suffix(".saved").replace(paths[1])
    other = service.paths(results["regression"])[0]
    original = paths[0].read_bytes()
    paths[0].write_bytes(other.read_bytes())
    exception("adoption_metadata_unavailable", service.apply, plan_id)
    paths[0].write_bytes(original)
    first.write_bytes(base64.b64decode(value["changes"][0]["content_base64"]))
    service.rollback(plan_id)
    require(not first.exists() and snapshots(paths[2]) == before, "unpublished rollback did not restore owned paths")
    recorded = {"uuid": "recorded-svn-fixture", "url": "svn://unavailable.invalid/suite", "revision": 42,
                "properties": {"svn:eol-style": "native"}, "externals": ["-r12 ^/lib lib"], "empty_directories": ["empty"]}
    require(adoption.svn_boundary("svn", "inspect_recorded", recorded) == recorded, "SVN metadata changed")
    exception("backend_unavailable", adoption.svn_boundary, "svn", "publish")
    exception("git_authority", adoption.svn_boundary, "git", "publish")
    perl = subprocess.run(["perl", str(ROOT / "bin/www/addtest.pl"), "-CTI_GROUPS", str(service.checkout / "cti_groups"),
                           "-w", "Regression/Old", "ignored.c"], capture_output=True, timeout=20,
                          env={**os.environ, "CTI_HOME": str(ROOT)})
    require(perl.returncode == 1 and b"Git-owned CTI_GROUPS" in perl.stderr, f"legacy SVN writer accepted Git scope: {perl.stderr}")
    require(snapshots(service.checkout) == before, "adoption changed the original Git checkout or approved masters")
    results.update({"ADP-01": "durable_ready_generation", "ADP-03": "precondition_metadata_and_owned_path_conflicts_preserved",
                    "active_inventory": before, "svn_recorded": recorded, "live_svn": "unavailable"})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.output.resolve())
    write(args.output / "receipt.json", result)
    print(args.output / "receipt.json")


if __name__ == "__main__":
    main()
