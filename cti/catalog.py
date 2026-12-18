"""Read-only snapshot and bounded API over the local SQLite projection."""

from collections import Counter, defaultdict
from functools import cached_property
from http import HTTPStatus
from io import BytesIO
import json
import re
from urllib.parse import parse_qs
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from .api import APIError, Payload, Route, header
from .attempt_evidence import evidence_context
from .ingest import BINARY_LIMIT
from .failure_analysis import active_rules, match_rule
from .known_failures import PREFIX as KNOWN_FAILURE_PREFIX
from .known_failures import update as update_known_failure
from .native_progress import present_progress
from .overview import comparison_snapshot
from .presentation import run_presentation
from .records import SHA256, StoreError, canonical, identity
from .replay import Replay, portable_sources
from .store import ArtifactTooLarge

COLLECTIONS = {"campaigns": "campaign", "runs": "run", "attempts": "attempt"}
ATTEMPT_ROUTE = re.compile(r"/v1/attempts/([0-9a-f]{64})(?:/(phases|artifacts|preservation|baseline|bundle|session|session-bundle|annotation|triage|triage-replay))?")
PUBLIC_FIELDS = {
    "campaign": ("label", "group", "provenance"),
    "run": ("label", "slot", "order", "state", "totals", "raw_counts", "normalization",
            "log_digest", "started_at", "compiler", "options", "provenance", "launcher_returncode", "regression",
            "test_groups", "worker_image", "target_machine", "target_id", "rerun_of"),
    "attempt": ("label", "fixture", "status", "category", "raw_tag", "expected_rejection", "preservation",
                "diagnostic_signal", "process_signal", "failure_returncode", "launcher_returncode", "provenance",
                "process_returncode", "target", "test_scope", "rerun_of_attempt", "harness", "failure_signature", "crash"),
    "phase": ("phase", "recipe", "outcome", "order", "diagnostic_signal", "process_signal", "failure_returncode", "elapsed_ms"),
}


def not_found():
    return APIError(HTTPStatus.NOT_FOUND, "not_found", "The requested record is not available")


def filters(query):
    try:
        values = parse_qs(query, keep_blank_values=True, max_num_fields=8)
        allowed = {"campaign", "run", "include", "exclude", "sort", "offset", "limit", "test_group"}
        if set(values) - allowed or any(len(items) != 1 or not items[0] for items in values.values()):
            raise ValueError
        return {key: values[key][0] for key in values}
    except ValueError as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_query", "Invalid or repeated query parameter") from exc


def bounded(rows, query):
    options = filters(query)
    try:
        offset, limit = int(options.get("offset", "0")), int(options.get("limit", "25"))
        sort = options.get("sort", "default")
        if not 0 <= offset or not 1 <= limit <= 100 or sort not in ("default", "label", "label-desc"):
            raise ValueError
        parents = [field for field in ("campaign", "run") if field in options]
        if any(not SHA256.fullmatch(options[field]) for field in parents):
            raise ValueError
    except ValueError as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_query", "Invalid pagination, parent ID, or sort") from exc
    included, excluded = options.get("include"), options.get("exclude")
    group = options.get("test_group")
    if group and (len(group) > 256 or any(char in group for char in "\r\n\0")):
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_query", "Invalid test group")
    selected = []
    for item in rows:
        if any(item.get(field + "_id") != options[field] for field in parents):
            continue
        if group and not (item.get("test") == group or item.get("test", "").startswith(group + "/")):
            continue
        tags = (item.get("status"), item.get("category"), item.get("state"), item.get("group"))
        if item.get("annotated_known"):
            tags += ("known",)
        if item.get("regression"):
            tags += ("regression",)
        if (included and included not in tags) or (excluded and excluded in tags):
            continue
        selected.append(item)
    if sort != "default":
        selected.sort(key=lambda item: ((item.get("label") or item.get("phase") or "").casefold(), item["id"]),
                      reverse=sort == "label-desc")
    end = min(offset + limit, len(selected))
    return {"items": selected[offset:end], "total": len(selected), "offset": offset, "limit": limit,
            "next_offset": end if end < len(selected) else None}


class Catalog:
    def __init__(self, store, sessions=None, session_state=None, enable_annotations=False, open_replay_in_terminal=False,
                 *, records=None, unavailable_objects=()):
        self.store = store
        self.unavailable_objects = set(unavailable_objects)
        self.sessions = sessions
        self.enable_annotations = enable_annotations
        self.open_replay_in_terminal = open_replay_in_terminal
        self.items = {kind: {} for kind in PUBLIC_FIELDS}
        self.test_labels = {}
        self.original_attempts = set()
        self.comparison_scopes = {}
        self.failure_annotations = defaultdict(list)
        self.manifests = {}
        self.baselines = {}
        self.session_keys = {}
        self.native_progress = {}
        self.objects = {}
        self.replay = Replay(store, session_state)
        if records is None:
            records = store.records()
        self.records = records
        self.run_records = {identity("run", row["key"]): row["data"] for row in records if row["kind"] == "run"}
        self.pins = {row["key"][0]: row["data"] for row in records if row["kind"] == "pin"}
        self.portable = ({identity("attempt", source[0]): source for source in portable_sources(records)}
                         if not self.unavailable_objects else {})
        future_failure_rules = active_rules(records)
        approved_runs = {}
        compared_runs = set()
        remote_cases = {}
        for row in records:
            kind, key, value = (row[field] for field in ("kind", "key", "data"))
            if kind not in PUBLIC_FIELDS:
                if kind == "manifest":
                    self.manifests[identity("attempt", key)] = value
                elif kind == "baseline":
                    self.baselines[key[0]] = value
                elif kind == "test":
                    self.test_labels[identity("campaign", key[:1]), key[1]] = value.get("label") or key[1]
                elif kind == "annotation" and key[0].startswith("open64-revisions:") and value.get("revision"):
                    approved_runs[key[0]] = identity("run", [key[0], value["revision"]])
                elif kind == "annotation" and key[0].startswith("web-test-launch:"):
                    compared_runs.update(job["run_id"] for job in value.get("jobs", []) if job.get("compiler_baselines"))
                elif kind == "annotation" and key[0].startswith(KNOWN_FAILURE_PREFIX):
                    self.failure_annotations[key[0].removeprefix(KNOWN_FAILURE_PREFIX)].append({**value, "version": row["version"]})
                continue
            item_id = identity(kind, key)
            view = {"id": item_id, **{field: value[field] for field in PUBLIC_FIELDS[kind] if field in value}}
            if kind != "campaign":
                view["campaign_id"] = identity("campaign", key[:1])
            if kind == "run":
                view["presentation"] = run_presentation(value)
                plan = value.get("remote_plan")
                if plan:
                    parent = plan.get("replay_of")
                    case = remote_cases.get((key[0], parent), parent) or key[1]
                    remote_cases[key[0], key[1]] = case
                    scope = tuple(plan.get(field) for field in ("packet_sha256", "launcher_sha256", "host", "profile"))
                    if plan.get("comparison"):
                        scope, case = (plan["comparison"], plan["launcher_sha256"]), plan["test"]
                    self.comparison_scopes[item_id] = scope, case
                elif value.get("suite_sha256"):
                    self.comparison_scopes[item_id] = (value["suite_sha256"], (value.get("options") or {}).get("GEMM")), None
            if kind in ("attempt", "phase"):
                view["run_id"] = identity("run", key[:2])
            if kind == "attempt":
                view["test"] = key[2]
                if key[3] == "original":
                    self.original_attempts.add(item_id)
                remote = value.get("remote_status")
                if remote:
                    if key[0] == "native-remote-h20" and value.get("status") == "failed":
                        view["h20_replay"] = True
                    reservation = remote.get("reservation", {})
                    view["remote"] = {
                        "connection": remote["connection"], "last_contact": remote.get("last_contact"),
                        "collection": remote["collection"], "state": reservation.get("state"),
                        "allocation": reservation.get("allocation"), "cancel_requested": reservation.get("cancel_requested"),
                        "job_id": (reservation.get("slurm") or {}).get("job_id"),
                        "observation": reservation.get("observation"),
                        "last_observed": reservation.get("last_observed_at"),
                        "missing": remote.get("missing", []),
                    }
                if value.get("native_plan_id") and value.get("status") in {"failed", "passed"}:
                    view["native_rerun"] = True
                if view.get("failure_signature") and future_failure_rules:
                    rule = match_rule(future_failure_rules, view, self.run_records.get(view["run_id"], {}))
                    if rule:
                        view["matched_failure_rule"] = rule
                view["baseline_id"] = value.get("baseline_id") or value.get("native_baseline_id")
                if value.get("launch_comparison"):
                    view["launch_comparison"] = value["launch_comparison"]
                self.session_keys[item_id] = value.get("session_attempt")
                if "native_progress" in value:
                    self.native_progress[item_id] = value["native_progress"]
            if kind == "phase":
                view["attempt_id"] = identity("attempt", key[:4])
            self.items[kind][item_id] = view

        for run_id in compared_runs & self.items["run"].keys():
            self.items["run"][run_id]["baseline_comparison"] = "/baseline-comparison?run=" + run_id
        for run_id in approved_runs.values():
            if run_id in self.items["run"]:
                self.items["run"][run_id]["approved_reference"] = True
        for attempt_id, history in self.failure_annotations.items():
            attempt = self.items["attempt"].get(attempt_id)
            if attempt and attempt.get("status") == "failed" and history[-1].get("known"):
                attempt["annotated_known"] = True

        for manifest in self.manifests.values():
            for entry in manifest["entries"]:
                if entry["sha256"]:
                    self.objects.setdefault(entry["sha256"], entry["path"])
        for item in self.items["run"].values():
            if item.get("log_digest"):
                self.objects[item["log_digest"]] = "summary.log"
        for baseline in self.baselines.values():
            digest = baseline.get("sha256")
            if isinstance(digest, str) and SHA256.fullmatch(digest):
                self.objects.setdefault(digest, "original-baseline.txt")
        self.ordered = {
            kind: sorted(items.values(), key=lambda item: (
                -item.get("order", 0), (item.get("label") or item.get("phase") or "").casefold(), item["id"],
            ))
            for kind, items in self.items.items()
        }

    @cached_property
    def run_comparisons(self):
        return comparison_snapshot(self)

    def logical_test(self, attempt):
        _, remote_case = self.comparison_scopes.get(attempt["run_id"], ((), None))
        return remote_case or attempt["test"]

    @property
    def test_history(self):
        return self.run_comparisons[0]

    @property
    def test_overview(self):
        return [row[1:] for row in self.test_history]

    @property
    def run_regressions(self):
        return self.run_comparisons[1]

    @property
    def regression_predecessors(self):
        return self.run_comparisons[2]

    def ordered_attempts(self):
        for item in self.ordered["attempt"]:
            if item["id"] in self.run_regressions.get(item["run_id"], ()):
                yield {**item, "regression": True}
            else:
                yield item

    def reference_comparison(self):
        campaigns = {key for key, value in self.items["campaign"].items() if value.get("group") == "reference"}
        runs = {key: [] for key in campaigns}
        for item in self.ordered["run"]:
            key = item["campaign_id"]
            if key in runs and item.get("state") == "completed" and item.get("totals"):
                if len(runs[key]) < 2:
                    runs[key].append(item["totals"])
        if not runs or any(len(history) != 2 for history in runs.values()):
            return {"latest": None, "previous": None}
        return {
            label: [sum(history[index][column] for history in runs.values()) for column in range(3)]
            for index, label in enumerate(("latest", "previous"))
        }

    def known_failure_report(self, run_id):
        run = self.lookup("run", run_id)
        campaign = self.lookup("campaign", run["campaign_id"])
        rows = defaultdict(list)
        for attempt in self.items["attempt"].values():
            if attempt["run_id"] != run_id or attempt.get("status") != "failed":
                continue
            archived = attempt.get("category") == "known"
            if not attempt.get("annotated_known") and not archived:
                continue
            note = self.failure_annotations[attempt["id"]][-1] if attempt.get("annotated_known") else {}
            rows[attempt.get("raw_tag") or "Unmapped"].append((attempt["test"], note.get("comment", "Imported classification")))
        lines = ["Known failures", f'Campaign {json.dumps(campaign["label"], ensure_ascii=False)}',
                 f'Run {json.dumps(run["label"], ensure_ascii=False)}']
        for tag, tests in sorted(rows.items()):
            lines.append(f"\n{json.dumps(tag, ensure_ascii=False)} ({len(tests)})")
            lines.extend("  " + "\t".join(json.dumps(value, ensure_ascii=False) for value in item) for item in sorted(tests))
        if not rows:
            lines.append("No known failures in this run.")
        data = ("\n".join(lines) + "\n").encode("utf-8", errors="backslashreplace")
        return Payload(data, "text/plain; charset=utf-8",
                       headers=(("Content-Disposition", 'attachment; filename="known-failures.txt"'),))

    def lookup(self, kind, identifier):
        item = self.items[kind].get(identifier)
        if item is None:
            raise not_found()
        return item

    def run_progress(self, identifier, query):
        run = self.lookup("run", identifier)
        attempts = [item for item in self.ordered["attempt"] if item["run_id"] == identifier]
        page = bounded(attempts, query)
        finished_phases = defaultdict(list)
        page_ids = {item["id"] for item in page["items"]}
        for phase in self.ordered["phase"]:
            if phase["attempt_id"] in page_ids:
                finished_phases[phase["attempt_id"]].append(phase)
        for index, item in enumerate(page["items"]):
            attempt = item["id"]
            session = ((attempt in self.portable and self.replay.session_state is not None)
                       or (self.sessions and attempt in self.sessions.bindings and self.session_keys[attempt]))
            observed = sorted(finished_phases[attempt], key=lambda phase: phase.get("order", 0))
            phase_progress = present_progress(self.native_progress.get(attempt), observed,
                                             status=item.get("status"))
            page["items"][index] = {**item, "phase_progress": phase_progress, "session_available": bool(
                item.get("status") == "failed" and session and not self.unavailable_objects)}
        return {"run": run, "attempts": page, "total": len(attempts),
                "counts": dict(Counter(item.get("status", "unknown") for item in attempts))}

    def attempt_data(self, identifier, detail, query):
        attempt = self.lookup("attempt", identifier)
        manifest = self.manifests.get(identifier, {"state": "unavailable", "entries": [], "requirements": []})
        if detail == "annotation":
            history = self.failure_annotations.get(identifier, ())
            return {"current": history[-1] if history else None, "recent_edits": list(reversed(history[-10:]))}
        if detail == "phases":
            phases = (row for row in self.ordered["phase"] if row["attempt_id"] == identifier)
            return bounded(phases, query)
        available_entries = [{**entry, "sha256": None, "unavailable": True}
                             if entry["sha256"] in self.unavailable_objects else entry
                             for entry in manifest["entries"]]
        if detail == "artifacts":
            return {"entries": available_entries}
        if detail == "preservation":
            result = {
                "manifest_state": manifest["state"], "replay_state": attempt.get("preservation", "unavailable"),
                "requirements": manifest.get("requirements", []),
                "mounts": manifest.get("mounts", []),
                "missing": [entry["path"] for entry in manifest["entries"] if entry["sha256"] is None],
                "session_available": bool(self.sessions and identifier in self.sessions.bindings
                                          and self.session_keys[identifier]),
            }
            if self.unavailable_objects:
                result["replay_problem"] = "This store is read-only until unavailable evidence is restored."
                result["replay_state"] = "inspection_only"
                result["missing"].extend(entry["path"] for entry in manifest["entries"]
                                         if entry["sha256"] in self.unavailable_objects)
                baseline = self.baselines.get(attempt.get("baseline_id"), {})
                if baseline.get("sha256") in self.unavailable_objects:
                    result["missing"].append(baseline.get("label", "Original baseline"))
                result["session_available"] = False
            source = self.portable.get(identifier)
            if source:
                try:
                    spec, _ = self.replay.bundle(identifier, source)
                except APIError as exc:
                    result["replay_problem"] = str(exc)
                else:
                    result.update(replay_state="portable_bundle_ready", session_kind="portable",
                                  session_available=self.replay.session_state is not None, portable_bundle=True,
                                  mounts=[{field: tree[field] for field in ("id", "destination", "read_only")}
                                          for tree in spec["trees"]], replay_phases=list(spec["phases"]))
            run = self.run_records.get(attempt["run_id"], {})
            plan = self.pins.get("native-plan:" + run.get("native_plan_id", ""))
            result["evidence"] = evidence_context(
                self.store, attempt, {**manifest, "entries": available_entries}, run, plan,
                self.baselines.get(attempt.get("baseline_id")),
                portable=result.get("portable_bundle", False), session_plan=source[1] if source else None,
                registered_session=result["session_available"],
            )
            if self.unavailable_objects:
                result["evidence"]["replay"] = "inspection_only"
                for role in result["evidence"]["context"].values():
                    if any(ref["sha256"] in self.unavailable_objects for ref in role["references"]):
                        role["state"] = "incomplete"
            return result
        if detail == "baseline":
            baseline = self.baselines.get(attempt.get("baseline_id"))
            if baseline and baseline.get("sha256") in self.unavailable_objects:
                baseline = {**baseline, "unavailable": True, "sha256": None}
            return {"id": attempt.get("baseline_id"), "original": baseline}
        if detail == "bundle":
            return self.bundle(identifier, manifest)
        if detail == "session-bundle":
            source = self.portable.get(identifier)
            if not source:
                raise not_found()
            return self.replay.download(identifier, source)
        return attempt

    def artifact(self, digest, headers):
        if digest not in self.objects:
            raise not_found()
        try:
            stream, size = self.store.open_verified_object(digest, snapshot=True)
        except StoreError as exc:
            raise APIError(HTTPStatus.CONFLICT, "artifact_unavailable", "The retained object could not be verified") from exc
        try:
            common = (("Accept-Ranges", "bytes"),)
            status = HTTPStatus.OK
            length = size
            requested_range = header(headers, "Range")
            if requested_range is not None:
                start, end = byte_range(requested_range, size)
                stream.seek(start)
                length = end - start + 1
                common += (("Content-Range", f"bytes {start}-{end}/{size}"),)
                status = HTTPStatus.PARTIAL_CONTENT
            content_type = "text/plain; charset=utf-8"
            if self.objects[digest].endswith(".tar.gz"):
                content_type = "application/octet-stream"
                common += (("Content-Disposition", 'attachment; filename="captured-artifact.tar.gz"'),)
            return Payload(stream, content_type, status, common, stream_length=length)
        except BaseException:
            stream.close()
            raise

    def read_verified(self, digest):
        try:
            return self.store.read_object(digest, max_bytes=BINARY_LIMIT)
        except ArtifactTooLarge as exc:
            raise APIError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "artifact_too_large",
                           "The object exceeds the local limit") from exc
        except StoreError as exc:
            raise APIError(HTTPStatus.CONFLICT, "artifact_unavailable", "The retained object could not be verified") from exc

    def bundle(self, identifier, manifest):
        if not manifest["entries"]:
            raise not_found()
        stream = BytesIO()
        size = 0
        with ZipFile(stream, "w", compression=ZIP_DEFLATED) as result:
            result.writestr(ZipInfo("manifest.json"), canonical({"attempt_id": identifier, **manifest}))
            for entry in manifest["entries"]:
                if entry["sha256"] is not None:
                    name = entry["path"]
                    if "\\" in name or any(part in ("", ".", "..") for part in name.split("/")):
                        raise APIError(HTTPStatus.CONFLICT, "invalid_manifest", "The bundle contains an invalid name")
                    data = self.read_verified(entry["sha256"])
                    size += len(data)
                    if size > BINARY_LIMIT:
                        raise APIError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "bundle_too_large", "The bundle exceeds the local limit")
                    result.writestr(ZipInfo("files/" + name), data)
        return Payload(stream.getvalue(), "application/zip",
                       headers=(("Content-Disposition", 'attachment; filename="opencti-evidence.zip"'),))

    def launch(self, identifier):
        self.lookup("attempt", identifier)
        if identifier in self.portable:
            return self.replay.launch(identifier, self.portable[identifier], open_terminal=self.open_replay_in_terminal)
        expected = self.session_keys.get(identifier)
        if self.sessions is None or not expected:
            raise APIError(HTTPStatus.CONFLICT, "session_unavailable", "This attempt has no qualified Terminal binding")
        return self.sessions.launch(identifier, expected)

    def resolve(self, path, query, headers, *, enable_replay=False):
        if path == "/v1/reference-comparison":
            return Route(read=self.reference_comparison)
        key = path.removeprefix("/v1/")
        if path.startswith("/v1/") and key in COLLECTIONS:
            if key == "attempts":
                return Route(read=lambda: bounded(self.ordered_attempts(), query))
            return Route(read=lambda: bounded(self.ordered[COLLECTIONS[key]], query))
        match = re.fullmatch(r"/v1/(campaigns|runs)/([0-9a-f]{64})", path)
        if match:
            collection, identifier = match.groups()
            return Route(read=lambda: self.lookup(COLLECTIONS[collection], identifier))
        match = re.fullmatch(r"/v1/runs/([0-9a-f]{64})/progress", path)
        if match:
            return Route(read=lambda: self.run_progress(match[1], query))
        match = re.fullmatch(r"/v1/runs/([0-9a-f]{64})/known-failures", path)
        if match:
            return Route(read=lambda: self.known_failure_report(match[1]))
        match = ATTEMPT_ROUTE.fullmatch(path)
        if match:
            identifier, detail = match.groups()
            if detail in ("triage", "triage-replay"):
                from .triage_routes import triage_route
                return triage_route(self, identifier, detail, query, enable_replay)
            if detail == "session":
                return Route(write=lambda: self.launch(identifier))
            if detail == "annotation" and self.enable_annotations:
                def write(payload):
                    try:
                        return update_known_failure(self.store, identifier, payload)
                    except (OSError, StoreError) as exc:
                        raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_unavailable",
                                       "The annotation could not be committed") from exc

                return Route(read=lambda: self.attempt_data(identifier, detail, query), write=write, json_body=True)
            return Route(read=lambda: self.attempt_data(identifier, detail, query))
        match = re.fullmatch(r"/v1/artifacts/([0-9a-f]{64})", path)
        if match:
            return Route(read=lambda: self.artifact(match[1], headers))
        return None


def byte_range(value, length):
    match = re.fullmatch(r"bytes=(\d{0,10})-(\d{0,10})", value)
    if match and length and (match[1] or match[2]):
        if match[1]:
            start = int(match[1])
            end = min(length - 1, int(match[2])) if match[2] else length - 1
        else:
            start, end = max(0, length - int(match[2])), length - 1
        if start <= end:
            return start, end
    raise APIError(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, "invalid_range", "The byte range is not available")
