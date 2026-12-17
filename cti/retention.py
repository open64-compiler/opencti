"""Preview and prune completed runs from the primary results store."""

from collections import defaultdict
from datetime import date
import re
import sqlite3

from .api import APIError, Route
from .catalog import Catalog
from .compiler_baselines import SNAPSHOT, approval_records, held_run_ids, now, registry_lock, snapshot_request
from .ingest import row
from .known_failures import PREFIX as KNOWN_FAILURE
from .records import SHA256, StoreError, canonical, identity, references
from .riscv_jobs import PREFIX as RISCV_JOB, TERMINAL as RISCV_TERMINAL
from .run_matrix import started_at
from .store import CHECKPOINT, TRANSACTION, atomic_write, decode, sha256, sync_dir
from .test_launcher import TICKET, TestLauncher

RECEIPT = "results-retention:"
RUN_CHILDREN = {"run", "attempt", "phase", "event", "manifest", "collection", "session"}
JOURNAL_NAME = re.compile(r"[0-9]{20}\.json")
CHECKPOINT_NAME = re.compile(r"[0-9]{20}-[a-f0-9]{64}\.json")
PREVIEW_LIMIT = 30


def cutoff(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise APIError(400, "invalid_cutoff", "Choose a date for the retention cutoff.")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise APIError(400, "invalid_cutoff", "Choose a valid date for the retention cutoff.") from error


def eligible_runs(store, latest, before, *, target=None, keep_runs=(), only_runs=None, excluding_snapshot=None):
    runs = {key: value["data"] for (kind, key), value in latest.items() if kind == "run"}
    run_ids = {identity("run", list(key)): key for key in runs}
    tickets = tuple(TestLauncher.tickets(latest.values()))
    ticket_targets = {job["run_id"]: job.get("target") for _, receipt in tickets for job in receipt["jobs"]}
    if any(identifier not in run_ids for identifier in keep_runs):
        raise APIError(400, "unknown_retained_run", "The keep file contains a run ID unavailable in this store.")
    attempt_runs = {}
    attempt_parents = []
    held = held_run_ids(latest.values(), excluding_snapshot) | set(keep_runs)
    protected = {run_ids[identifier] for identifier in held if identifier in run_ids}
    parents = defaultdict(set)
    for key, run in runs.items():
        started = started_at(run)
        provider = run.get("target_id") or ticket_targets.get(identity("run", list(key)))
        if ((only_runs is not None and identity("run", list(key)) not in only_runs)
                or (target is not None and provider != target) or run.get("state") != "completed"
                or not started or started.date() >= before or run.get("docker_job")):
            protected.add(key)
        if run.get("rerun_of") in run_ids:
            parents[key].add(run_ids[run["rerun_of"]])
        replay = (run.get("remote_plan") or {}).get("replay_of")
        if replay:
            parents[key].add((key[0], replay))
        reference = ((run.get("report") or {}).get("reference") or {}).get("revision")
        if reference:
            parents[key].add((key[0], reference))
    for (kind, key), record in latest.items():
        if kind == "attempt":
            attempt_runs[identity("attempt", list(key))] = key[:2]
            ancestor = record["data"].get("rerun_of_attempt")
            if ancestor:
                attempt_parents.append((key[:2], ancestor))
            remote = record["data"].get("remote_status")
            if remote and remote.get("remote_ack") != "acknowledged":
                protected.add(key[:2])
        elif kind == "session":
            protected.add(key[:2])

    for child, ancestor in attempt_parents:
        if ancestor in attempt_runs:
            parents[child].add(attempt_runs[ancestor])

    for (kind, key), record in latest.items():
        if kind != "annotation":
            continue
        name = key[0]
        data = record["data"]
        if name.startswith(RISCV_JOB) and data["state"] not in RISCV_TERMINAL:
            items = data.get("descriptors", data["request"]["cases"])
            protected.update(attempt_runs[item["original_attempt"]] for item in items
                             if item["original_attempt"] in attempt_runs)
        elif name.startswith("open64-revisions:") and data.get("revision"):
            protected.add((name, data["revision"]))
        elif name.startswith(KNOWN_FAILURE):
            attempt = name.removeprefix(KNOWN_FAILURE)
            if attempt in attempt_runs:
                protected.add(attempt_runs[attempt])

    # Keep a web submission intact while any of its jobs must remain.
    for _, ticket in tickets:
        jobs = ticket["jobs"]
        keys = {run_ids[job["run_id"]] for job in jobs if job["run_id"] in run_ids}
        if len(keys) != len(jobs):
            protected.update(keys)
        if keys:
            first = next(iter(keys))
            parents[first].update(keys)
            for key in keys:
                parents[key].add(first)

    if protected & runs.keys() and runs.keys() - protected:
        catalog = Catalog(store, records=list(latest.values()))
        for run_id, earlier_ids in catalog.regression_predecessors.items():
            parents[run_ids[run_id]].update(run_ids[earlier] for earlier in earlier_ids)

    pending = list(protected)
    while pending:
        for parent in parents[pending.pop()] - protected:
            protected.add(parent)
            pending.append(parent)
    return {key: run for key, run in runs.items() if key not in protected}, run_ids


def prune_rows(store, history, before, *, target=None, keep_runs=(), only_runs=None, excluding_snapshot=None):
    latest = {}
    for entry, _ in history:
        for record in entry["records"]:
            key = record["kind"], tuple(record["key"])
            if key not in latest or record["version"] > latest[key]["version"]:
                latest[key] = record
    selected, run_ids = eligible_runs(store, latest, before, target=target, keep_runs=keep_runs, only_runs=only_runs,
                                     excluding_snapshot=excluding_snapshot)
    saved = {}
    owned_pins = set()
    selected_plans = set()
    kept_plans = set()
    for (kind, key), record in latest.items():
        if kind == "attempt" and key[:2] in selected:
            owned_pins.add("native-retention:" + identity("attempt", list(key)))
        if kind == "run" and record["data"].get("native_plan_id"):
            plans = selected_plans if key in selected else kept_plans
            plans.add(record["data"]["native_plan_id"])
    for ticket, data in TestLauncher.tickets(latest.values()):
        jobs = data["jobs"]
        if jobs and all(run_ids.get(job["run_id"]) in selected for job in jobs):
            # Retain the request identity so retrying a pruned ticket cannot relaunch it.
            saved[TICKET + ticket] = {**data, "jobs": [], "pruned": True}
        else:
            kept_plans.update(job["plan_id"] for job in jobs if "plan_id" in job)
    for plan in selected_plans - kept_plans:
        name = "native-plan:" + plan
        pin = latest.get(("pin", (name,)))
        if pin and decode(store.read_object(pin["data"]["sha256"])).get("launch_parent_plan"):
            owned_pins.add(name)

    entries = []
    retained = set()
    for transaction, _ in history:
        records = []
        for record in transaction["records"]:
            kind, key = record["kind"], record["key"]
            if (kind in RUN_CHILDREN and tuple(key[:2]) in selected) or (kind == "pin" and key[0] in owned_pins):
                continue
            if kind == "annotation" and excluding_snapshot and key == [SNAPSHOT + excluding_snapshot]:
                continue
            if kind == "annotation" and key[0] in saved:
                record = {**record, "data": saved[key[0]], "objects": []}
            records.append(record)
        if records:
            entries.append((transaction["transaction_id"], records))
            retained.update(references(records))
    return selected, entries, retained


def publish_checkpoint(store, head, transactions):
    previous = None
    entries = []
    for number, (transaction, records) in enumerate(transactions, 1):
        entry = {"schema": TRANSACTION, "transaction_id": transaction, "sequence": number,
                 "previous": previous, "records": records}
        previous = sha256(canonical(entry))
        entries.append((entry, previous))
    raw = canonical({"schema": CHECKPOINT, "entries": [entry for entry, _ in entries]})
    point = {"sequence": len(entries), "digest": sha256(raw)}
    atomic_write(store.checkpoint_file(point), raw)
    # Validate versions and references before switching the authoritative head.
    # A crash before the switch leaves the old journal valid and the projection rebuildable.
    store.rebuild(entries)
    updated = {**head, "sequence": len(entries), "digest": previous, "checkpoint": point}
    atomic_write(store.root / "head.json", canonical(updated))
    return updated


def cleanup(store, head, retained, candidates):
    for digest in candidates - retained:
        store.object_file(digest).unlink(missing_ok=True)
    point = head["checkpoint"]
    for path in (store.root / "journal").iterdir():
        if JOURNAL_NAME.fullmatch(path.name):
            number = int(path.stem)
            if number <= point["sequence"] or number > head["sequence"]:
                path.unlink(missing_ok=True)
    checkpoint = store.checkpoint_file(point)
    for path in checkpoint.parent.iterdir():
        if CHECKPOINT_NAME.fullmatch(path.name) and path != checkpoint:
            path.unlink(missing_ok=True)
    for directory in ("objects", "journal", "checkpoints"):
        sync_dir(store.root / directory)


class Retention:
    def __init__(self, store, *, target=None, keep_runs=()):
        self.store = store
        self.target = target
        self.keep_runs = tuple(sorted(set(keep_runs)))
        self.scope = {"target": target, "keep_runs": list(self.keep_runs)} if target is not None or self.keep_runs else {}

    def plan(self, before, head, history, digests):
        selected, transactions, kept = prune_rows(self.store, history, before, target=self.target,
                                                 keep_runs=self.keep_runs)
        reclaim = digests - kept
        ordered = sorted(selected.items(), key=lambda item: (started_at(item[1]), item[0]), reverse=True)
        impact = {"before": before.isoformat(), "runs": len(selected), "objects": len(reclaim),
                  "bytes": sum(self.store.object_file(digest).stat().st_size for digest in reclaim),
                  "samples": [{"id": identity("run", list(key)), "label": run["label"], "started_at": run["started_at"]}
                              for key, run in ordered[:PREVIEW_LIMIT]]}
        identity_fields = [head, impact["before"]]
        if self.scope:
            identity_fields.append(self.scope)
        token = sha256(canonical(identity_fields))
        return {"preview_id": token, **impact}, transactions, kept, reclaim

    def preview(self, body):
        before = cutoff(body.get("before"))
        if set(body) != {"before"}:
            raise APIError(400, "invalid_prune", "Enter a cutoff date to preview pruning.")
        try:
            with registry_lock(self.store), self.store.locked():
                return self.plan(before, *self.store.verified_history())[0]
        except (OSError, StoreError, sqlite3.Error) as error:
            raise APIError(503, "retention_unavailable", "Could not verify the primary results store.") from error

    def apply(self, body):
        before = cutoff(body.get("before"))
        token = body.get("preview_id")
        if set(body) != {"before", "preview_id"} or not isinstance(token, str) or not SHA256.fullmatch(token):
            raise APIError(400, "invalid_prune", "Preview the pruning operation first.")
        key = RECEIPT + token
        try:
            with registry_lock(self.store), self.store.locked():
                head, history, digests = self.store.verified_history()
                previous = next((record["data"] for entry, _ in history for record in entry["records"]
                                 if record["kind"] == "annotation" and record["key"] == [key]), None)
                if previous is not None:
                    report = previous["report"]
                    if report["before"] != before.isoformat() or previous.get("scope", {}) != self.scope:
                        raise APIError(409, "retention_changed", "The cutoff or scope changed. Preview again.")
                    cleanup(self.store, head, digests, set(previous["objects"]))
                    return report
                report, transactions, kept, reclaim = self.plan(before, head, history, digests)
                if report["preview_id"] != token:
                    raise APIError(409, "retention_changed", "The results store changed. Preview again.")
                if not report["runs"]:
                    return report
                receipt = {"report": report, "objects": sorted(reclaim)}
                if self.scope:
                    receipt["scope"] = self.scope
                transactions.append((key, [row("annotation", [key], receipt)]))
                updated = publish_checkpoint(self.store, head, transactions)
                cleanup(self.store, updated, kept, reclaim)
                return report
        except (OSError, StoreError, sqlite3.Error) as error:
            raise APIError(503, "retention_unavailable", "Pruning could not finish. Retry the same preview to reconcile it.") from error

    def baseline_plan(self, identifier, reason, actor, head, history, digests):
        records = [record for entry, _ in history for record in entry["records"]]
        snapshots, aliases = approval_records(records)
        snapshot = snapshots.get(identifier)
        if not snapshot or snapshot["state"] != "retired":
            raise APIError(409, "baseline_not_retired", "Retire the retained reference before pruning it.")
        used = identifier in aliases.values() or any(
            ref["snapshot"] == identifier
            for _, ticket in TestLauncher.tickets(records)
            for job in ticket["jobs"]
            for ref in job.get("compiler_baselines", {}).values()
        )
        if used:
            raise APIError(409, "baseline_in_use", "An active alias or retained submission still needs this reference.")
        owned = set(snapshot["runs"]) - held_run_ids(records, identifier)
        selected, transactions, kept = prune_rows(self.store, history, date.max, only_runs=owned,
                                                   excluding_snapshot=identifier)
        if owned != {identity("run", list(key)) for key in selected}:
            raise APIError(409, "baseline_evidence_in_use", "Retained results, replay or debugging still need this evidence.")
        reclaim = digests - kept
        scope = {"snapshot": identifier, "reason": reason, "actor": actor}
        token = sha256(canonical([head, "compiler-baseline-prune", scope]))
        report = {"snapshot": identifier, "version": snapshot["version"], "preview_id": token,
                  "runs": len(selected), "objects": len(reclaim),
                  "bytes": sum(self.store.object_file(digest).stat().st_size for digest in reclaim)}
        return report, scope, transactions, kept, reclaim

    def preview_baseline(self, body, actor):
        identifier, reason = snapshot_request(body, {"snapshot", "reason"})
        with registry_lock(self.store), self.store.locked():
            return self.baseline_plan(identifier, reason, actor, *self.store.verified_history())[0]

    def apply_baseline(self, body, actor):
        identifier, reason = snapshot_request(body, {"snapshot", "reason", "preview_id"})
        token = body["preview_id"]
        if not isinstance(token, str) or not SHA256.fullmatch(token):
            raise APIError(400, "invalid_prune", "Preview the baseline pruning operation first.")
        key = RECEIPT + token
        with registry_lock(self.store), self.store.locked():
            head, history, digests = self.store.verified_history()
            previous = next((record["data"] for entry, _ in history for record in entry["records"]
                             if record["kind"] == "annotation" and record["key"] == [key]), None)
            if previous is not None:
                if previous.get("scope") != {"snapshot": identifier, "reason": reason, "actor": actor}:
                    raise APIError(409, "retention_changed", "The administrator or scope changed. Preview again.")
                cleanup(self.store, head, digests, set(previous["objects"]))
                return previous["report"]
            # Reject stale previews before computing any deletion.
            expected = sha256(canonical([head, "compiler-baseline-prune", {
                "snapshot": identifier, "reason": reason, "actor": actor,
            }]))
            if token != expected:
                raise APIError(409, "retention_changed", "The results store changed. Preview again.")
            report, scope, transactions, kept, reclaim = self.baseline_plan(identifier, reason, actor, head, history, digests)
            audited = {"state": "pruned", "id": identifier, "version": report["version"], "pruned_at": now(), **scope}
            receipt = {"report": report, "scope": scope, "objects": sorted(reclaim)}
            transactions.append((key, [row("annotation", [SNAPSHOT + identifier], audited),
                                       row("annotation", [key], receipt)]))
            updated = publish_checkpoint(self.store, head, transactions)
            cleanup(self.store, updated, kept, reclaim)
            return report

    def resolve(self, path):
        if path == "/v1/admin/retention/preview":
            return Route(write=self.preview, json_body=True)
        if path == "/v1/admin/retention/apply":
            return Route(write=self.apply, json_body=True)
        return None
