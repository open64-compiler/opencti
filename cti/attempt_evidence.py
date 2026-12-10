"""Read model for the immutable inputs, execution context, and return of an attempt."""

import json

from .records import StoreError
from .remote_gpu import replay_packet_problems

SCHEMA = "opencti.attempt-evidence/v1"


def evidence_context(store, attempt, manifest, run, native_plan, baseline, *, portable=False, session_plan=None,
                     registered_session=False):
    files = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}

    def artifact(name):
        return {"name": name, "sha256": files[name], "location": "artifact"}

    def reference(name, digest, location="object"):
        return {"name": name, "sha256": digest, "location": location}

    roles = {
        "sources": [artifact(name) for name in files
                    if name.startswith(("source/", "sources/")) or name in {"source.c", "probe.c"}],
        "commands": [artifact(name) for name in files if name == "recipe.json" or name.endswith(".sh")],
        "environment": [artifact(name) for name in files if name == "TMEnv" or name.endswith(".env")],
        "baseline": [artifact(name) for name in files if name in {"expected.out", "oracle-manifest.json"}
                     or name.endswith((".out.master", ".err.master"))],
        "dependencies": [artifact(name) for name in files if name in {"worker-provenance.json", "toolchain.json"}],
    }
    if baseline and not roles["baseline"]:
        roles["baseline"].append(reference(baseline.get("label", "Original baseline"), baseline.get("sha256")))
    for item in manifest.get("requirements", ()):
        roles["dependencies"].append(reference(item["name"], item.get("sha256") or item.get("image_id"), "requirement"))

    harness = attempt.get("harness")
    old_docker = run.get("docker_plan") or {}
    packet_digest = (native_plan or {}).get("inputs_sha256") or old_docker.get("input_sha256")
    if packet_digest:
        roles["sources"].append(reference("Pinned suite input archive", packet_digest))
    if session_plan:
        for path, _ in session_plan.get("files", ()):
            roles["sources"].append(reference(path, session_plan.get("inputs_sha256"), "packet"))
        for path in session_plan.get("dsl", {}).get("tools", session_plan.get("tools", ())):
            roles["dependencies"].append(reference(path, None, "requirement"))
    replay = "private_session" if portable else "registered_session" if registered_session else None

    remote = run.get("remote_plan")
    if remote:
        harness = harness or "registered-script"
        digest = remote.get("packet_sha256")
        if digest:
            roles["sources"].append(reference("Pinned H20 input packet", digest))
        if remote.get("launcher_sha256"):
            roles["commands"].append(reference("Saved H20 worker launcher", remote["launcher_sha256"]))
        if digest:
            roles["commands"].append(reference("Registered launcher and arguments", digest, "packet"))
            roles["environment"].append(reference("Declared CUDA settings", digest, "packet"))
        inventory = remote.get("replay_inventory") or {}
        if attempt.get("remote", {}).get("collection") == "acknowledged" and digest:
            try:
                raw = store.read_object(digest, max_bytes=2 * 1024 * 1024)
                if not replay_packet_problems(raw):
                    store.read_object(remote["launcher_sha256"], max_bytes=1024 * 1024)
                    inventory = json.loads(raw)["replay"]
                    replay = replay or "provider_replay"
            except (KeyError, StoreError):
                pass
        for name in inventory.get("baselines", ()):
            roles["baseline"].append(reference(name, digest, "packet"))
        if "gpu.json" in files:
            roles["dependencies"].append(artifact("gpu.json"))
    elif attempt.get("provenance", {}).get("provider") == "dtm-native-pilot":
        if attempt.get("raw_tag") == "DiffPgmOut" and files.get("capture.tar") and files.get("toolchain.json"):
            replay = replay or "provider_replay"
    if "submission.json" in files:
        roles["commands"].append(artifact("submission.json"))
        harness = harness or "riscv-regression"
    if replay is None:
        replay = "inspection_only" if any(files.values()) or any(roles.values()) else "unavailable"

    fields = {}
    for role, entries in roles.items():
        if not entries:
            state = "unrecorded"
        elif any(item["sha256"] is None and item["location"] != "requirement" for item in entries):
            state = "incomplete"
        elif all(item["location"] == "requirement" for item in entries):
            state = "external"
        else:
            state = "recorded"
        fields[role] = {"state": state, "references": entries}
    return {"schema": SCHEMA, "harness": harness, "replay": replay,
            "context": fields, "artifacts": manifest["entries"]}
