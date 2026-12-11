"""Review a retained native comparison and publish a new pinned baseline plan."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path

from .adapters.native_recipe import build_recipe
from .catalog import identity
from .ingest import BINARY_LIMIT, row as record
from .native_catalog import NATIVE_OPTIONS, pin_plan, retained_plan
from .snapshots import Entry, archive_entries, pack
from .store import Store, StoreError, canonical, sha256

PREFIX = "baseline-review:"


def comparison(store, attempt_id, records):
    attempt = next((row for row in reversed(records) if row["kind"] == "attempt"
                    and identity("attempt", row["key"]) == attempt_id), None)
    if not attempt or attempt["data"].get("raw_tag") not in {"DiffPgmOut", "DiagnosticMismatch"}:
        raise ValueError("Choose a retained native output or diagnostic mismatch")
    data = attempt["data"]
    plan = retained_plan(store, data.get("native_plan_id"), records)
    if plan.get("options_reader") != NATIVE_OPTIONS or not data.get("native_replay"):
        raise ValueError("The original native comparison must be replayable")
    replay = data["native_replay"]
    master = replay.get("baseline_path")
    old = replay.get("baseline_sha256")
    if not master or not old:
        raise ValueError("The comparison must have a retained suite master")
    manifest = next((row["data"] for row in reversed(records)
                     if row["kind"] == "manifest" and row["key"] == attempt["key"]), {})
    if manifest.get("state") != "verified":
        raise ValueError("The comparison manifest is unavailable")
    files = {row["path"]: row["sha256"] for row in manifest["entries"]}
    recipe = json.loads(store.read_object(files["recipe.json"], max_bytes=BINARY_LIMIT))
    if data["raw_tag"] == "DiagnosticMismatch":
        phase = next(phase for phase in recipe["phases"] if phase["mode"] == "diagnostic_baseline")
        report = data["native_result"]["phases"][-1]
        if report["phase"] != phase["name"] or report["steps"][-1]["returncode"] != phase["diagnostic"]["exit_code"]:
            raise ValueError("The diagnostic phase or tool exit differs from the declared rejection")
        observed = recipe["stem"] + ".err"
    else:
        observed = next(phase["output"] for phase in recipe["phases"] if phase.get("output"))
        phase = recipe["phases"][-1]
        if phase["mode"] == "filtered_compare":
            observed += f".filter-{len(phase['argv']) - 1}"
    scope = sha256(canonical([plan.get("baseline_root", plan["id"]), master]))
    return {"attempt": attempt_id, "plan": plan["id"], "master": master, "old": old,
            "generation": plan.get("baseline_generation", plan["id"]),
            "candidate": files[observed], "artifact": observed, "scope": scope}


def propose(store, attempt_id, author):
    provenance = comparison(store, attempt_id, store.records())
    store.read_object(provenance["candidate"], max_bytes=BINARY_LIMIT)
    store.read_object(provenance["old"], max_bytes=BINARY_LIMIT)
    data = {**provenance, "author": editor(author)}
    identifier = sha256(canonical(data))
    key = PREFIX + "proposal:" + identifier
    store.commit(key, [record("annotation", [key], data, {data["candidate"], data["old"], data["plan"]})])
    return {"proposal": identifier, **data}


def editor(value):
    value = value.strip()
    if not value or len(value) > 120 or any(ord(char) < 32 for char in value):
        raise ValueError("Enter a reviewer name")
    return value


def approve(store, proposal, old_digest, reviewer):
    reviewer = editor(reviewer)
    key = PREFIX + "approval:" + proposal
    with (store.root / ".baseline-review.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = store.records()
        proposals = PREFIX + "proposal:" + proposal
        data = next((row["data"] for row in records if row["kind"] == "annotation" and row["key"] == [proposals]), None)
        if not data or data["old"] != old_digest:
            raise ValueError("Review the proposal and confirm its expected old digest")
        approved = [row for row in records if row["kind"] == "annotation"
                    and row["key"][0].startswith(PREFIX + "approval:") and row["data"]["scope"] == data["scope"]]
        prior = next((row["data"] for row in approved if row["key"] == [key]), None)
        if prior:
            return prior
        # A lineage can advance only from its most recently approved plan.
        # The plan check also prevents an ABA change back to an earlier digest.
        if approved and not any(row["data"]["plan"] == data["generation"] for row in approved):
            raise ValueError("Baseline changed since review. Propose from the currently approved plan.")
        if any(row["data"]["supersedes"] == data["generation"] for row in approved):
            raise ValueError("Baseline changed since review. Propose from the currently approved plan.")
        source = retained_plan(store, data["plan"], records)
        entries = archive_entries(store.read_object(source["inputs_sha256"], max_bytes=BINARY_LIMIT), allow_links=True)
        original = entries[data["master"]]
        if sha256(original.data) != old_digest:
            raise ValueError("The pinned plan no longer agrees with the reviewed digest")
        candidate = store.read_object(data["candidate"], max_bytes=BINARY_LIMIT)
        entries[data["master"]] = Entry(original.mode, candidate)
        for test in source["tests"]:
            build_recipe(test, entries, native_only=True)
        packet = pack(entries)
        archive_entries(packet, allow_links=True)
        plan = {**source, "baseline_root": source.get("baseline_root", source["id"]),
                "inputs_sha256": sha256(packet), "baseline_review": proposal}
        plan.pop("id")
        plan.pop("rerun_origin", None)
        plan.pop("baseline_generation", None)
        plan_id = sha256(canonical(plan))
        result = {"proposal": proposal, "scope": data["scope"], "reviewer": reviewer, "old": old_digest,
                  "new": data["candidate"], "supersedes": data["generation"], "source_plan": source["id"], "plan": plan_id,
                  "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        pin_plan(store, packet, plan, records=[record("annotation", [key], result, [plan_id])])
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    proposal = commands.add_parser("propose")
    proposal.add_argument("attempt")
    proposal.add_argument("--author", required=True)
    approval = commands.add_parser("approve")
    approval.add_argument("proposal")
    approval.add_argument("--expected-old", required=True)
    approval.add_argument("--reviewer", required=True)
    args = parser.parse_args()
    store = Store(args.state_dir)
    try:
        result = (propose(store, args.attempt, args.author) if args.action == "propose"
                  else approve(store, args.proposal, args.expected_old, args.reviewer))
    except (ValueError, OSError, StoreError, KeyError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
