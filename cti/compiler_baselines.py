"""Named, immutable compiler-result references in the primary results store."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from html import escape
import json
from pathlib import Path
import re
import sqlite3
import stat

from .api import APIError, Payload, Route, equal, header
from .ingest import BINARY_LIMIT, row
from .native_catalog import retained_plan
from .overview import transition
from .records import SHA256, StoreError, canonical, identity
from .snapshots import archive_entries, pack
from .store import sha256

ALIASES = ("release_baseline", "latest_stable")
TARGETS = {"local", "java-dtm"}
BUILD = "compiler-baseline-build:"
SNAPSHOT = "compiler-baseline-snapshot:"
ALIAS = "compiler-baseline-alias:"
ADMIN_ROOT = "/v1/admin/compiler-baselines"
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}_(\d{4}_\d{2}_\d{2}_\d{2}_\d{2})")
COMPILER_OPTIONS = {"COMPILER_VERSION", "CC", "CXX", "FC", "F77", "F90", "LD", "AS", "AR", "RANLIB"}
VERDICTS = {"passed", "failed"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def registry_lock(store):
    # Always acquire ahead of the store lock. Submit, approve and prune share it.
    with (store.root / ".compiler-baselines.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def version_name(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise APIError(400, "invalid_compiler_version", "Use compilerName_YYYY_MM_DD_HH_MM in UTC.")
    try:
        datetime.strptime(match[1], "%Y_%m_%d_%H_%M")
    except ValueError as error:
        raise APIError(400, "invalid_compiler_version", "Use a valid UTC build date and time.") from error
    return value


def requested_aliases(value):
    if (not isinstance(value, list) or any(name not in ALIASES for name in value)
            or len(set(value)) != len(value)):
        raise APIError(400, "invalid_baseline_selection", "Choose distinct named compiler baselines.")
    return sorted(value)


def annotations(records, prefix):
    # Projection order has monotonically increasing versions per key.
    return {record["key"][0].removeprefix(prefix): record for record in records
            if record["kind"] == "annotation" and record["key"][0].startswith(prefix)}


def approval_records(records):
    snapshots = {key: item["data"] for key, item in annotations(records, SNAPSHOT).items()
                 if item["data"].get("state") != "pruned"}
    aliases = {key: item["data"]["snapshot"] for key, item in annotations(records, ALIAS).items()
               if item["data"]["snapshot"] is not None}
    return snapshots, aliases


def held_run_ids(records, excluding=None):
    snapshots, _ = approval_records(records)
    return {run for key, snapshot in snapshots.items() if key != excluding for run in snapshot["runs"]}


def scope(plan, packet):
    files = archive_entries(packet, allow_links=True)
    suite = sha256(pack({name: entry for name, entry in files.items() if name not in {"run.opt", "extra.opt"}}))
    profile = {key: value for key, value in plan.get("compile_profile", {}).items() if key not in {"name", "compiler"}}
    return sha256(canonical([suite, plan["schema"], plan["platform"], plan.get("options_reader"), profile]))


def fingerprint(test):
    options = {key: entry["value"] for key, entry in test["options"].items() if key not in COMPILER_OPTIONS}
    return sha256(canonical([options, test.get("recipe"), test.get("launch_flags", []),
                             bool(test.get("compile_only")), test.get("regression_extension")]))


def bind(plan, packet, names, registry):
    snapshots, aliases = registry
    profile = scope(plan, packet)
    selected = {item["id"]: fingerprint(item) for item in plan["tests"]}
    references = {}
    for name in names:
        snapshot_id = aliases.get(f"{name}:{profile}")
        snapshot = snapshots.get(snapshot_id)
        cases = snapshot["profiles"][profile] if snapshot else {}
        references[name] = {
            "snapshot": snapshot_id, "version": snapshot["version"] if snapshot else None, "profile": profile,
            "cases": {test: ("missing" if test not in cases else "matched" if signature == cases[test]["fingerprint"]
                             else "incompatible") for test, signature in selected.items()},
        }
    return references


def comparison_links(job):
    return {name: {"version": item["version"], "snapshot": item["snapshot"],
                   "coverage": dict(Counter(item["cases"].values()))}
            for name, item in job.get("compiler_baselines", {}).items()}


def record_version(name, data, previous):
    record = row("annotation", [name], data)
    record["version"] = previous["version"] + 1 if previous else 1
    return record


def reference_data(store, records, run_ids, image):
    runs = {identity("run", record["key"]): record for record in records if record["kind"] == "run"}
    candidates = {}
    for record in records:
        if record["kind"] == "attempt" and record["key"][-1] == "original":
            candidates.setdefault(tuple(record["key"][:2]), {})[record["key"][2]] = record
    profiles = {}
    for identifier in run_ids:
        current = runs.get(identifier)
        if not current:
            raise APIError(404, "baseline_run_missing", "A reference run is unavailable in the primary results store.")
        run = current["data"]
        if run.get("state") != "completed" or not run.get("native_plan_id") or run.get("worker_image") != image:
            raise APIError(409, "baseline_run_unqualified", "Use completed native runs from the registered compiler image.")
        plan = retained_plan(store, run["native_plan_id"], records)
        if plan["image_id"] != image:
            raise APIError(409, "baseline_run_unqualified", "The saved plan uses a different compiler image.")
        packet = store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
        cases = profiles.setdefault(scope(plan, packet), {})
        attempts = candidates.get(tuple(current["key"]), {})
        for test in plan["tests"]:
            name = test["id"]
            attempt = attempts.get(name)
            if not attempt or attempt["data"]["status"] not in VERDICTS:
                continue
            if name in cases:
                raise APIError(409, "baseline_overlap", "Choose one verdict per test in each comparison profile.")
            data = attempt["data"]
            cases[name] = {"fingerprint": fingerprint(test), "run_id": identifier,
                           "attempt_id": identity("attempt", attempt["key"]), "status": data["status"],
                           "raw_tag": data.get("raw_tag")}
    profiles = {key: cases for key, cases in profiles.items() if cases}
    if not profiles:
        raise APIError(409, "baseline_run_unqualified", "The reference runs contain no completed test verdicts.")
    return profiles


class Credential:
    """A server-side grant whose actor is recorded in the journal."""

    def __init__(self, path):
        file = Path(path)
        if file.is_symlink() or stat.S_IMODE(file.stat().st_mode) & 0o077:
            raise ValueError("Compiler baseline credentials must be a private file with mode 0600.")
        value = json.loads(file.read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or set(value) != {"actor", "token"}
                or not isinstance(value["actor"], str) or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,100}", value["actor"])
                or not isinstance(value["token"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value["token"])):
            raise ValueError("Configure an actor and a private generated token for compiler baseline operations.")
        self.actor = value["actor"]
        self.token = value["token"]

    def authorize(self, headers):
        browser = header(headers, "Origin") is not None or any(name.lower().startswith("sec-fetch-") for name in headers)
        if browser or not equal(header(headers, "Authorization"), "Bearer " + self.token):
            raise APIError(403, "baseline_permission_required", "This operation requires its dedicated administrator credential.")


def disabled(_headers):
    raise APIError(403, "baseline_admin_disabled", "This baseline administration role is not configured.")


class CompilerBaselines:
    def __init__(self, store, maintainer=None, administrator=None):
        self.store = store
        self.maintainer = maintainer
        self.administrator = administrator

    def catalog(self):
        snapshots, aliases = approval_records(self.store.records())
        return {"aliases": {name: sorted({key for alias, key in aliases.items() if alias.startswith(name + ":")})
                            for name in ALIASES},
                "snapshots": [{field: item[field] for field in ("id", "version", "state", "runs", "approved_at")}
                              for item in snapshots.values()]}

    def register(self, body, actor):
        version = version_name(body.get("version"))
        image, revision = body.get("image"), body.get("revision")
        if (set(body) != {"version", "image", "revision"} or not isinstance(image, str)
                or not image.startswith("sha256:") or not SHA256.fullmatch(image[7:])
                or not isinstance(revision, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision)):
            raise APIError(400, "invalid_compiler_build", "Supply a symbolic version, pinned image ID, and full source revision.")
        data = {"version": version, "image": image, "revision": revision}
        with registry_lock(self.store):
            builds = annotations(self.store.records(), BUILD)
            previous = builds.get(version)
            if previous:
                if any(previous["data"][field] != value for field, value in data.items()):
                    raise APIError(409, "compiler_version_exists", "This version already names a different compiler build.")
                return previous["data"]
            if any(build["data"]["image"] == image for build in builds.values()):
                raise APIError(409, "compiler_image_registered", "This compiler image already has a registered version.")
            data.update(actor=actor, recorded_at=now())
            self.store.commit(BUILD + version, [row("annotation", [BUILD + version], data)])
        return data

    def approve(self, body, actor):
        if set(body) != {"version", "alias", "runs"} or body.get("alias") not in ALIASES:
            raise APIError(400, "invalid_baseline_approval", "Supply a named baseline, compiler version, and retained run IDs.")
        alias, version, runs = body["alias"], version_name(body["version"]), body["runs"]
        if (not isinstance(runs, list) or not 1 <= len(runs) <= 40
                or any(not isinstance(run, str) or not SHA256.fullmatch(run) for run in runs) or len(set(runs)) != len(runs)):
            raise APIError(400, "invalid_baseline_runs", "Supply 1–40 distinct retained run IDs.")
        runs = sorted(runs)
        with registry_lock(self.store):
            records = self.store.records()
            build = annotations(records, BUILD).get(version)
            if not build:
                raise APIError(404, "compiler_version_unknown", "Register the compiler build before approving a baseline.")
            identifier = sha256(canonical([version, runs]))
            existing = annotations(records, SNAPSHOT).get(identifier)
            if existing and existing["data"]["state"] != "retained":
                raise APIError(409, "baseline_retired", "This reference was retired. Approve a new reference run.")
            snapshot = existing["data"] if existing else {
                "id": identifier, "version": version, "runs": runs, "state": "retained",
                "profiles": reference_data(self.store, records, runs, build["data"]["image"]),
                "actor": actor, "approved_at": now(),
            }
            batch = [] if existing else [row("annotation", [SNAPSHOT + identifier], snapshot)]
            names = annotations(records, ALIAS)
            for profile in sorted(snapshot["profiles"]):
                name = alias + ":" + profile
                previous = names.get(name)
                if not previous or previous["data"]["snapshot"] != identifier:
                    batch.append(record_version(ALIAS + name, {
                        "alias": alias, "profile": profile, "snapshot": identifier, "actor": actor, "approved_at": now(),
                    }, previous))
            if batch:
                self.store.commit("compiler-baseline-approval:" + sha256(canonical(batch)), batch)
        return {"alias": alias, "snapshot": identifier, "version": version, "profiles": sorted(snapshot["profiles"])}

    def retire(self, body, actor):
        identifier, reason = snapshot_request(body, {"snapshot", "reason"})
        with registry_lock(self.store):
            records = self.store.records()
            snapshots, aliases = approval_records(records)
            snapshot = snapshots.get(identifier)
            if not snapshot:
                raise APIError(404, "baseline_snapshot_missing", "The retained snapshot is unavailable.")
            if snapshot["state"] == "retired":
                return {"snapshot": identifier, "state": "retired"}
            if identifier in aliases.values():
                raise APIError(409, "baseline_active_alias", "Reassign every active alias before retiring its snapshot.")
            previous = annotations(records, SNAPSHOT)[identifier]
            entry = record_version(SNAPSHOT + identifier,
                                   {**snapshot, "state": "retired", "retirement": {"actor": actor, "reason": reason,
                                                                                 "at": now()}}, previous)
            self.store.commit("compiler-baseline-retire:" + identifier, [entry])
        return {"snapshot": identifier, "state": "retired"}

    def resolve(self, path, retention):
        actions = {
            ADMIN_ROOT + "/register": (self.maintainer, self.register),
            ADMIN_ROOT + "/approve": (self.maintainer, self.approve),
            ADMIN_ROOT + "/retire": (self.administrator, self.retire),
            ADMIN_ROOT + "/prune/preview": (self.administrator, retention.preview_baseline),
            ADMIN_ROOT + "/prune/apply": (self.administrator, retention.apply_baseline),
        }
        if path in actions:
            grant, action = actions[path]
            return Route(write=lambda body: safe_action(action, body, grant.actor), json_body=True,
                         authorize=grant.authorize if grant else disabled)
        if path == "/v1/compiler-baselines":
            return Route(read=lambda: safe_action(self.catalog))
        return None


def safe_action(action, *args):
    try:
        return action(*args)
    except (OSError, StoreError, sqlite3.Error) as error:
        raise APIError(503, "baseline_store_unavailable", "The primary results store could not be verified.") from error


def snapshot_request(body, keys):
    identifier, reason = body.get("snapshot"), body.get("reason")
    if (set(body) != keys or not isinstance(identifier, str) or not SHA256.fullmatch(identifier)
            or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500
            or any(ord(char) < 32 for char in reason)):
        raise APIError(400, "invalid_baseline_snapshot", "Supply a snapshot ID and an administrative reason.")
    return identifier, reason.strip()


def report(records, identifier):
    snapshots, _ = approval_records(records)
    picked = next((job for record in records if record["kind"] == "annotation"
                   and record["key"][0].startswith("web-test-launch:")
                   for job in record["data"].get("jobs", ())
                   if job["run_id"] == identifier and job.get("compiler_baselines")), None)
    if picked is None:
        raise APIError(404, "baseline_comparison_missing", "No named comparison was selected for this run.")
    run_key = [picked["campaign"], picked["run_key"]]
    attempts = {record["key"][2]: record for record in records
                if record["kind"] == "attempt" and record["key"][:2] == run_key and record["key"][-1] == "original"}
    rows = {}
    for alias, ref in picked["compiler_baselines"].items():
        cases = snapshots.get(ref["snapshot"], {}).get("profiles", {}).get(ref["profile"], {})
        tests = []
        for name, coverage in ref["cases"].items():
            candidate = attempts.get(name, {})
            result = candidate.get("data", {})
            reference = cases.get(name) if coverage == "matched" else None
            state = coverage if coverage != "matched" else "missing" if not reference else "incomplete"
            if reference and result.get("status") in VERDICTS:
                state = transition(result, reference)
            tests.append({"test": name, "state": state, "reference": reference, "candidate": result.get("status"),
                          "attempt_id": identity("attempt", candidate["key"]) if candidate else None})
        rows[alias] = {"version": ref["version"], "snapshot": ref["snapshot"], "tests": tests,
                       "counts": dict(Counter(test["state"] for test in tests))}
    return {"run": identifier, "comparisons": rows}


def render_report(data, prefix=""):
    labels = {"regression": "Regression", "fixed": "Recovered", "changed": "Changed failure",
              "failing": "Still failing", "passing": "Still passing", "missing": "No reference",
              "incompatible": "Incompatible inputs or options", "incomplete": "Incomplete or not run"}
    sections = []
    for alias, item in data["comparisons"].items():
        totals = ", ".join(f"{count} {labels[state].lower()}" for state, count in sorted(item["counts"].items()))
        rows = []
        for test in item["tests"]:
            name = escape(test["test"])
            if test["attempt_id"]:
                name = f'<a href="{prefix}/?run={data["run"]}#attempt-{test["attempt_id"]}">{name}</a>'
            ref = test["reference"]
            reference = "—" if not ref else f'<a href="{prefix}/?run={ref["run_id"]}#attempt-{ref["attempt_id"]}">{escape(ref["status"])}</a>'
            rows.append(f'<tr><th scope="row">{name}</th><td>{reference}</td>'
                        f'<td>{escape(test["candidate"] or "—")}</td><td>{labels[test["state"]]}</td></tr>')
        sections.append(f'<section><h2>{escape(alias)} · {escape(item["version"] or "No matching reference")}</h2>'
                        f'<p>{escape(totals)}</p><table><thead><tr><th>Test</th><th>Reference</th><th>Experimental</th>'
                        f'<th>Comparison</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>')
    return Payload(('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" '
                    'content="width=device-width, initial-scale=1"><title>Compiler baseline comparisons</title>'
                    '<link rel="stylesheet" href="/dashboard.css"><body><main class="shell">'
                    f'<p><a href="{prefix}/?run={data["run"]}">Results</a> · <a href="/run-matrix">Run matrix</a></p>'
                    f'<h1>Compiler baseline comparisons</h1>{"".join(sections)}</main></body></html>').encode("utf-8"),
                   "text/html; charset=utf-8")
