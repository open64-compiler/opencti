"""Validate browser-created and standalone sessions from retained local Docker evidence."""

import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from urllib.request import ProxyHandler, build_opener
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.store import Store, sha256
from tools.cti_session.cli import Sessions
from validation.phase1.acceptance import read_json, service
from validation.phase2.check_p2_01 import inventory, request
from validation.phase2.check_p2_02 import MASTER, TESTS, config, finish, post, start, write_inputs
from validation.phase2.check_p2_03 import require, row_for, wait_for


def capture_case(output, store, image):
    inputs = output / "source-and-master.tar"
    entries = write_inputs(inputs)
    settings = output / "docker.json"
    headers = config(settings, image, inputs, entries[MASTER].data)
    with service(store, docker_config=settings) as address:
        plan = post(address, "/v1/run-plans", {"test": TESTS[0]}, headers)
        job = finish(address, start(address, plan, headers, "portable-debugging"))["job"]
        require(job["result_tag"] == "DiffPgmOut", "expected a captured mismatch")
        wait_for(lambda: not row_for(store, job)["docker_dispatch"]["cleanup_pending"])
    require(not (store.root / "docker-work" / job["id"]).exists(), "the original execution spool was not removed")
    return job, inputs, settings, headers


def guarded_requests(address, job, store, native):
    route = f"/v1/attempts/{job['attempt_id']}/session"
    with build_opener(ProxyHandler({})).open(address + "/", timeout=5) as response:
        page = response.read().decode()
    token, intent = [re.search(fr'name="cti-browser-{name}" content="([^"]+)"', page)[1] for name in ("token", "intent")]
    valid = {"Authorization": "Bearer " + token, "X-CTI-Intent": intent, "Origin": address, "Sec-Fetch-Site": "same-origin"}
    rows, resources = store.records(), inventory()
    observations = []
    for method, headers, status in (
        ("POST", {}, 401),
        ("POST", {"Authorization": "Bearer wrong"}, 401),
        ("POST", {**valid, "Origin": "https://foreign.example"}, 403),
        ("POST", {**valid, "X-CTI-Intent": "wrong"}, 403),
        ("POST", {k: v for k, v in valid.items() if k != "Origin"}, 403),
        ("POST", {k: v for k, v in valid.items() if k != "X-CTI-Intent"}, 403),
        ("POST", {**native, "Origin": address}, 403),
        ("GET", {"Sec-Purpose": "prefetch"}, 405),
        ("HEAD", {}, 405),
    ):
        read, _ = request(address, method, route, headers=headers)
        require(read == status, f"session policy returned {read} for {method}, expected {status}")
        observations.append([method, status])
    require(request(address, "POST", "/v1/attempts/" + "f" * 64 + "/session", headers=native)[0] == 404,
            "invalid attempt anchor could create a session")
    require(store.records() == rows and inventory() == resources and not (store.root / "debug-sessions").exists(),
            "rejected creation changed store or resources")
    return observations


def invoke(registry, action, *args, expect=0):
    process = subprocess.run([str(ROOT / "tools/cti-session"), "--state-dir", str(registry), action, *map(str, args)],
                             capture_output=True, timeout=100)
    require(process.returncode == expect, f"{action} returned {process.returncode}: {process.stderr.decode(errors='replace')}")
    return process.stdout


def phases(registry, session, comparison):
    for stage, expected in (("compile", 0), ("run", 0), ("compare", comparison)):
        invoke(registry, "phase", session, stage, expect=expected)


def original_scope(store):
    return [row for row in store.records() if row["kind"] != "session"]


def verify_dashboard(output, store, job, settings, headers):
    resources, original = inventory(), original_scope(store)
    env = os.environ.copy()
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if chrome.is_file():
        env.setdefault("CTI_CHROME_PATH", str(chrome))
    with service(store, docker_config=settings) as address:
        denied = guarded_requests(address, job, store, headers)
        subprocess.run(["node", "validation/phase2/browser.cjs", address + "/?run=" + job["run_id"],
                        job["attempt_id"], str(output)], env=env, cwd=ROOT, check=True, timeout=100)
        receipt = json.loads((output / "browser.json").read_bytes())
        require(original_scope(store) == original, "opening a session changed original evidence")
    bundle = output / "replay.zip"
    require(sha256(bundle.read_bytes()) == receipt["bundle_sha256"], "browser bundle differs from the session pin")
    registry = store.root / "debug-sessions"
    engine = Sessions(registry)
    session_id = receipt["session_id"]
    with engine.locked(session_id) as (_, session):
        container = engine.docker.inspect("container", session["container"])
        volumes = {tree["volume"] for tree in session["trees"]}
        engine.verify_owner(container, session)
    try:
        require(invoke(registry, "exec", session_id, "--", "cat", "probe.c").find(b"shared.H") >= 0,
                "original source is missing from session")
        phases(registry, session_id, 1)
        invoke(registry, "exec", session_id, "--", "bash", "-c",
               "printf polluted > /tmp/opencti/replay-baseline/expected.out", expect=1)
        invoke(registry, "exec", session_id, "--", "bash", "-c",
               "printf '%s\\n' '#include <stdio.h>' 'int main(void) { puts(\"expected A\"); return 0; }' > probe.c")
        engine.docker.call("container", "rm", "-f", container["Id"])
        require(inventory()["volume"] >= volumes, "removing the container removed private volumes")
        require(b'puts("expected A")' in invoke(registry, "exec", session_id, "--", "cat", "probe.c"),
                "the edit was lost on reconnect")
        after = engine.docker.inspect("container", receipt["container"])
        require(after["Id"] != container["Id"], "the session did not recreate the removed private container")
        phases(registry, session_id, 0)
        invoke(registry, "exec", session_id, "--", "test", "!", "-f", "probe.result")
        edited = output / "edited-session.zip"
        invoke(registry, "export", session_id, "--output", edited)
        with ZipFile(edited) as exported:
            manifest = json.loads(exported.read("manifest.json"))
            require(manifest["schema"] == "opencti.session-derivative/v1" and manifest["attempt_id"] == job["attempt_id"],
                    "edited evidence did not have its own identity")
            with tarfile.open(fileobj=BytesIO(exported.read("work.tar"))) as work:
                require(work.extractfile("work/Regression/Snapshot/probe.out").read() == b"expected A\n",
                        "edited bundle did not retain the repaired output")
    finally:
        invoke(registry, "remove", session_id)
    require(inventory() == resources and original_scope(store) == original, "session cleanup touched original evidence or resources")
    require(len([row for row in store.records() if row["kind"] == "session" and row["key"][-1] == session_id]) == 1,
            "the dashboard session reference was not retained")
    return {"session": receipt, "denied": denied, "private_container_recreated": True, "edited_compare": 0,
            "original_compare": 1, "original_hash": receipt["bundle_sha256"]}


def standalone(bundle, registry):
    before = inventory()
    receipt = json.loads(invoke(registry, "open", "--bundle", bundle, "--no-attach", "--json"))
    session = receipt["session_id"]
    try:
        require(receipt["readiness"]["replay_ready"], "offline session is not replay ready")
        phases(registry, session, 1)
        actual = invoke(registry, "exec", session, "--", "cat", "probe.out").decode().strip()
        require(actual == "C A dirty shared work-A", f"replay lost the captured dependency or initial work: {actual}")
    finally:
        invoke(registry, "remove", session)
    require(inventory() == before, "standalone session left unexpected Docker resources")
    return {"actual": actual, "compile": 0, "run": 0, "compare": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep validation state outside the checkout")
    output.mkdir(mode=0o700)
    store = Store.create(output / "state")
    job, _, settings, headers = capture_case(output, store, args.image)
    result = verify_dashboard(output, store, job, settings, headers)
    result["standalone"] = standalone(output / "replay.zip", output / "offline-sessions")
    (output / "receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
