"""Dispatch pinned native plans and collect observed phases into the local store."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import shutil
import sys
import tarfile
import time

from .adapters import native_dsl
from .adapters.native_recipe import build_recipe
from .adapters.regression_catalog import fail
from .backends.docker import DockerWorker, WorkerError
from .catalog import identity
from .failure_analysis import signature
from .harness_result import VERDICTS, verify_return
from .ingest import BINARY_LIMIT, Batch, row
from .native_catalog import CAMPAIGN, NATIVE_OPTIONS, RUN_KEY, require_runnable, retained_plan
from .native_progress import worker_events
from .records import StoreError
from .snapshots import INPUT_ROOT, archive_entries, read_regular
from .store import Store, atomic_write, canonical, sha256
from .worker_profiles import application_preflight, build_preflight, regression_preflight, worker_for

WORKER_SOURCE = Path(__file__).with_name("phase_worker.py")
EXECUTE = (f'mkdir -p {INPUT_ROOT}\n'
           f'tar --no-same-owner -xf /cti-input/inputs.tar -C {INPUT_ROOT}\n'
           'exec /usr/bin/python3 /cti-input/worker.py')
CANCEL_PREFIX = "native-cancel:"


def dispatch_boundary(name):
    """Fault injection point for the native harness recovery checks."""


def latest(records, kind, key):
    return next((item for item in reversed(records) if item["kind"] == kind and item["key"] == key), None)


def get_run(records, run_key):
    if not RUN_KEY.fullmatch(run_key):
        fail("invalid_run_key", "Use the key of a prepared native run")
    matches = [record for campaign in (CAMPAIGN, native_dsl.CAMPAIGN)
               if (record := latest(records, "run", [campaign, run_key])) is not None]
    if len(matches) > 1:
        raise StoreError("native run key is ambiguous")
    record = matches[0] if matches else None
    if record is None:
        fail("unknown_run", "The native run has not been prepared")
    return record


def update(record, data):
    return {**record, "version": record["version"] + 1, "data": {**record["data"], **data}}


def request_cancel(store, run_key):
    record = get_run(store.records(), run_key)
    if record["data"]["state"] not in ("planned", "running"):
        return {"run_key": run_key, "state": record["data"]["state"]}
    marker = CANCEL_PREFIX + run_key
    store.commit(marker, [row("annotation", [marker], {"cancel_requested": True})])
    return {"run_key": run_key, "state": "cancel_requested"}


def cancelled(records, run_key):
    return latest(records, "annotation", [CANCEL_PREFIX + run_key]) is not None


def optional(path, limit=BINARY_LIMIT):
    try:
        return read_regular(path, limit)
    except (FileNotFoundError, ValueError):
        return None


def observation(root, recipe, recipe_digest, stopped_reason, *, capture_limit=BINARY_LIMIT, cooperative_cancellation=False):
    """A completed launcher is only evidence once its complete return has been verified."""
    files = {}
    for phase in recipe["phases"]:
        for index, _ in enumerate(phase["argv"]):
            for stream in ("stdout", "stderr"):
                name = f"{phase['name']}.{index}.{stream}"
                if (sample := optional(root / name, 64 * 1024)) is not None:
                    files[name] = sample
    try:
        tail = optional(root / "trace.json")
        trace = json.loads(tail) if tail is not None else {}
        phases = trace.get("phases", [])
        if not stopped_reason and trace.get("recipe_sha256") == recipe_digest and trace.get("tag") == "ArtifactLimit":
            stopped_reason = "ArtifactLimit"
    except (ValueError, KeyError, TypeError, AttributeError):
        phases = []
    try:
        raw = optional(root / "evidence.tar", capture_limit)
        result = optional(root / "result.json")
        if result is None or raw is None:
            raise ValueError("missing worker result")
        report, returned = verify_return(recipe, recipe_digest, result, raw, max_bytes=capture_limit,
                                         cooperative_cancellation=cooperative_cancellation)
        files["observation.json"] = result
        files.update(returned)
        return report, files, raw
    except (KeyError, TypeError, ValueError, tarfile.TarError):
        state = "cancelled" if stopped_reason == "cancelled" else "incomplete"
        return {"phases": phases, "verdict": state, "tag": stopped_reason or "UnverifiedCollection"}, files, None


class NativeHarness:
    def __init__(self, store, plan):
        require_runnable(plan)
        if "linux_toolchain" in plan and not getattr(self, "managed_transfer", False):
            raise ValueError("Use a trusted managed dTM pool for direct Linux plans")
        self.store = store
        self.plan = plan
        self.dsl = plan["schema"] == native_dsl.PLAN
        self.worker = native_dsl.worker_for(plan["image_id"], plan.get("resources")) if self.dsl else worker_for(plan, DockerWorker)
        self.packet = store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
        self.entries = archive_entries(self.packet, allow_links=True)
        self.scope = sha256(canonical(str(store.root.resolve())))
        self.capture_limit = plan.get("resources", {}).get("capture_mib", 8) * 1024 * 1024

    def workspace(self, identifier):
        base = self.store.root / "native-work"
        root = base / identifier
        for path in (base, root, root / "input", root / "output"):
            path.mkdir(mode=0o700, exist_ok=True)
            if path.is_symlink() or not path.is_dir():
                raise StoreError("the native work spool is not a private directory")
        return root

    def engine(self, dispatch):
        if not dispatch.get("engine") or self.worker.engine_id() != dispatch["engine"]:
            raise WorkerError("original_engine_unavailable", "Reconnect to the original native Docker engine")

    def inspect(self, name, identifier, container_id=None):
        # Docker can miss a single read while a worker is independently running.
        # Retry the same identity without creating or restarting a container.
        for retry in range(3):
            try:
                return self.worker.inspect(name, identifier, self.scope, container_id)
            except WorkerError as exc:
                if exc.code != "docker_disconnected" or retry == 2:
                    raise
                time.sleep(0.2 * (retry + 1))

    def install(self, attempt, report, files, raw, recipe, harness):
        key = attempt["key"]
        plan_id = self.plan["id"]
        identifier = identity("attempt", key)
        batch = Batch()
        state = report["verdict"]
        acknowledge = raw is not None and state != "incomplete"
        files["recipe.json"] = canonical(recipe)
        files.setdefault("observation.json", canonical(report))
        roles = {"inputs.tar": self.plan["inputs_sha256"], "plan.json": plan_id}
        details = {}
        if raw is not None:
            roles["results.tar"] = batch.data(raw)
        masters = recipe.get("baseline", {})
        master = recipe["stem"] + ".err.master"
        if master not in masters:
            master = recipe["stem"] + ".out.master"
        commands = {argv[0] for phase in recipe["phases"] for argv in phase["argv"]}
        compilers = {recipe["environment"].get(key, "") for key in ("CC", "CXX", "FC")}
        if self.plan.get("regression_worker"):
            shell_tools = {"diagnostic_baseline": "/usr/bin/cmp", "filtered_compare": "/usr/bin/diff",
                           "exit_compare": "/usr/bin/diff"}
            commands.update(shell_tools[phase["mode"]] for phase in recipe["phases"] if phase["mode"] in shell_tools)
        tools = sorted(path for path in commands | compilers | set(recipe.get("tools", ())) if path.startswith("/"))
        replay = {"test": key[2], "unit": recipe["unit"], "stem": recipe["stem"], "image_id": self.worker.image,
                  "platform": self.plan["platform"], "inputs_sha256": self.plan["inputs_sha256"],
                  "files": recipe["files"], "tools": tools}
        if self.capture_limit != BINARY_LIMIT:
            replay["capture_limit"] = self.capture_limit
        if "resources" in self.plan:
            replay["resources"] = self.plan["resources"]
        if acknowledge:
            details["native_replay"] = {**replay, "application": True} if recipe.get("application") else replay
        if acknowledge and master in masters:
            source = masters[master]
            expected = self.entries[source].data if source is not None else b""
            if files.get(master) != expected:
                raise StoreError("native return does not match the pinned comparison master")
            roles["expected.out"] = digest = batch.data(expected)
            baseline_id = "native-master:" + digest
            batch.add("baseline", [baseline_id], {"label": "Original native comparison master", "sha256": digest}, [digest])
            details = {"native_baseline_id": baseline_id,
                       "native_replay": {**replay, "baseline_path": source, "baseline_sha256": digest,
                                         **({"baseline_workfile": master} if master.endswith(".err.master") else {})}}
        if acknowledge and state == "failed":
            failure = next((phase for phase in report["phases"] if phase["disposition"] == "failed"), None)
            if failure:
                details["failure_signature"] = signature(report["tag"], failure, files)
                if "crash" in failure:
                    details["crash"] = {**failure["crash"], "image": self.worker.image}
        if recipe.get("dsl"):
            metadata = recipe["dsl"]
            details.update(target=metadata["target"], test_scope=metadata["scope"])
            if acknowledge:
                details["native_replay"] = {**replay, "dsl": metadata}
            oracle = metadata["oracle"]
            if oracle:
                manifest = canonical({"files": oracle})
                digest = batch.data(manifest)
                files["oracle-manifest.json"] = manifest
                baseline_id = "native-dsl-oracle:" + digest
                batch.add("baseline", [baseline_id], {"label": "Original DSL oracle", "sha256": digest}, [digest])
                details["native_baseline_id"] = baseline_id
            failed = next((phase for phase in report["phases"] if phase["disposition"] == "failed"), None)
            if failed:
                step = failed["steps"][-1]
                details.update(process_signal=failed.get("process_signal_name"), diagnostic_signal=failed.get("diagnostic_signal"),
                               process_returncode=step["returncode"])
        if any(phase["name"] == "pgo-train" for phase in recipe["phases"]):
            details["test_scope"] = "profile-guided"
        if profile := self.plan.get("compile_profile"):
            details.update(target=f"{profile['march']}/{profile['abi']}", test_scope="compile-only")
        for index, observation in enumerate(report["phases"], 1):
            name = observation["phase"]
            step = observation["steps"][-1]
            batch.add("phase", [*key, name], {"phase": name, "order": index,
                                            "outcome": observation["disposition"], "recipe": name,
                                            "process_signal": observation.get("process_signal_name", step["signal"]),
                                            "diagnostic_signal": observation.get("diagnostic_signal"),
                                            "failure_returncode": step["returncode"],
                                            **({"elapsed_ms": observation["elapsed_ms"]} if "elapsed_ms" in observation else {})})
            batch.add("event", [*key, f"phase.{name}"], {"sequence": index, **observation})
        if "linux_toolchain" in self.plan:
            # Direct workers have no immutable Docker image for a portable session.
            details.pop("native_replay", None)
            details["linux_toolchain"] = self.plan["linux_toolchain"]
        batch.records.append(update(attempt, {**details, "status": state, "category": state, "raw_tag": report["tag"],
                                               "preservation": "inspection_only", "native_result": report,
                                               "harness": harness,
                                               "expected_rejection": any(p["disposition"] == "expected_rejection"
                                                                         for p in report["phases"])}))
        batch.artifact(key, files, missing=() if acknowledge else ("verified-worker-return",),
                       requirements=({"name": "Direct Linux toolchain " + self.worker.toolchain}
                                     if "linux_toolchain" in self.plan else
                                     {"name": "Pinned native Docker image", "image_id": self.worker.image},))
        batch.add("pin", ["native-retention:" + identifier], {"sha256": plan_id, "roles": roles}, roles.values())
        batch.add("collection", key, {"state": "acknowledged" if acknowledge else "incomplete", "manifest_version": 1})
        self.store.commit("native-collect:" + identifier, batch.records, batch.objects)
        dispatch_boundary("after_collection")
        return self.store.records()

    def cleanup(self, key, identifier, records):
        collection = latest(records, "collection", key)
        if not collection or collection["data"]["state"] != "acknowledged":
            return
        attempt = latest(records, "attempt", key)
        dispatch = attempt["data"].get("native_dispatch", {})
        root = self.store.root / "native-work" / identifier
        if dispatch.get("scope") != self.scope or not root.exists():
            return
        self.engine(dispatch)
        name = f"opencti-native-{self.scope[:16]}-{identifier}"
        container = self.inspect(name, identifier, dispatch["container_id"])
        if container is not None:
            self.worker.remove(container)
        if root.is_symlink() or root.parent.is_symlink():
            raise StoreError("the native work spool is not a private directory")
        shutil.rmtree(root)

    def dependencies(self):
        return {name.removeprefix("dependencies/"): entry for name, entry in self.entries.items()
                if name.startswith("dependencies/") and entry.data is not None}

    def stage_dependencies(self, directory):
        directory.mkdir(mode=0o700, exist_ok=True)
        for name, entry in self.dependencies().items():
            path = directory / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.resolve().is_relative_to(directory.resolve()):
                raise StoreError("the native dependency spool is outside its workspace")
            if entry.link is not None:
                if path.is_symlink() and path.readlink().as_posix() == entry.link:
                    continue
                path.symlink_to(entry.link)
            else:
                atomic_write(path, entry.data, mode=0o500 if entry.mode & 0o111 else 0o400)

    def verify_dependencies(self, directory):
        expected = self.dependencies()
        if (directory.is_symlink() or not directory.is_dir()
                or {item.relative_to(directory).as_posix() for item in directory.rglob("*")
                    if item.is_file() or item.is_symlink()} != set(expected)
                or any((not (directory / name).is_symlink()
                        or (directory / name).readlink().as_posix() != entry.link) if entry.link is not None
                       else read_regular(directory / name) != entry.data for name, entry in expected.items())):
            raise StoreError("the mounted DSL dependencies do not match the pinned packet")

    def save_progress(self, attempt, identifier, output, digest):
        progress = attempt["data"].get("native_progress")
        if progress is None:
            return attempt
        previous = progress["events"]
        events = worker_events(output / "progress.json", digest, progress["phases"], previous)
        if events == previous:
            return attempt
        attempt = update(attempt, {"native_progress": {**progress, "events": events}})
        self.store.commit(f"native-progress:{identifier}:{len(events)}", [attempt])
        return attempt

    def attempt(self, key, recipe, harness):
        identifier = identity("attempt", key)
        name = f"opencti-native-{self.scope[:16]}-{identifier}"
        records = self.store.records()
        attempt = latest(records, "attempt", key)
        if attempt["data"]["status"] in VERDICTS:
            self.cleanup(key, identifier, records)
            return
        encoded = canonical(recipe)
        digest = sha256(encoded)
        root = self.workspace(identifier)
        dispatch = attempt["data"].get("native_dispatch")
        if dispatch is None:
            if cancelled(records, key[1]):
                self.install(attempt, {"verdict": "cancelled", "phases": [], "tag": "cancelled"}, {}, None, recipe, harness)
                return
            # Separate stores can use the same run key on one Docker engine.
            probe_owner = f"{self.scope[:16]}-{identifier[:12]}"
            if self.dsl:
                native_dsl.check_worker(self.worker, recipe["dsl"]["tools"])
            elif self.plan.get("compile_profile"):
                build_preflight(self.worker, self.plan["compile_profile"], probe_owner)
            elif self.plan.get("regression_worker"):
                regression_preflight(self.worker, self.plan["regression_worker"], probe_owner, recipe.get("tools", ()))
            elif recipe.get("application") and self.plan.get("resources"):
                application_preflight(self.worker, probe_owner)
            elif self.plan.get("options_reader") == NATIVE_OPTIONS:
                self.worker.preflight(probe_owner, native_only=True)
            else:
                self.worker.preflight(probe_owner)
            program = WORKER_SOURCE.read_bytes()
            dispatch = {"engine": self.worker.engine_id(), "scope": self.scope, "container_id": None,
                        "recipe_sha256": digest, "program_sha256": sha256(program)}
            for filename, data in (("recipe.json", encoded), ("worker.py", program), ("inputs.tar", self.packet)):
                atomic_write(root / "input" / filename, data)
            if self.dsl:
                self.stage_dependencies(root / "input" / "dependencies")
            phases = [phase["name"] for phase in recipe["phases"] if phase["argv"]]
            attempt = update(attempt, {"status": "running", "native_dispatch": dispatch,
                                       "native_progress": {"phases": phases, "events": []}})
            self.store.commit("native-dispatch:" + identifier, [attempt])
        # An interrupted dispatch retains the exact worker staged before a controller upgrade.
        if (dispatch["scope"] != self.scope or dispatch["recipe_sha256"] != digest
                or dispatch["program_sha256"] != sha256(read_regular(root / "input" / "worker.py"))
                or any(read_regular(root / "input" / filename) != data for filename, data in (
                    ("recipe.json", encoded), ("inputs.tar", self.packet)))):
            raise StoreError("native staged inputs or controller scope differ from the committed dispatch")
        if self.dsl:
            self.verify_dependencies(root / "input" / "dependencies")
        self.engine(dispatch)
        container = self.inspect(name, identifier, dispatch["container_id"])
        stopped_reason = None
        if container is None and dispatch["container_id"]:
            stopped_reason = "WorkerLost"
        elif container is None and not cancelled(self.store.records(), key[1]):
            mounts = [(root / "input", "/cti-input", True), (root / "output", "/cti-output", False)]
            if self.dsl:
                mounts.append((root / "input" / "dependencies", native_dsl.DEPENDENCIES, True))
            self.worker.create(name, identifier, self.scope, ["/bin/bash", "-ec", EXECUTE], mounts,
                               self.worker.limits["timeout_seconds"])
            container = self.inspect(name, identifier)
            if container is None:
                raise WorkerError("worker_unavailable", "The native worker was not observed after creation")
        if container is not None:
            if dispatch["container_id"] is None:
                if container.state != "created":
                    raise WorkerError("unverified_worker", "Cannot bind a native worker that has already started")
                dispatch = {**dispatch, "container_id": container.id}
                attempt = update(attempt, {"native_dispatch": dispatch})
                self.store.commit("native-bound:" + identifier, [attempt])
            if container.state == "created" and not cancelled(self.store.records(), key[1]):
                self.worker.start(container)
                container = self.inspect(name, identifier, dispatch["container_id"])
            while container is not None and container.state not in ("exited", "dead"):
                attempt = self.save_progress(attempt, identifier, root / "output", digest)
                if cancelled(self.store.records(), key[1]):
                    stopped_reason = "cancelled"
                    if container.state == "created":
                        break
                    self.worker.stop(container)
                time.sleep(0.2)
                container = self.inspect(name, identifier, dispatch["container_id"])
            if container is None:
                stopped_reason = "WorkerLost"
            elif container.exit_code == 124 and stopped_reason is None:
                stopped_reason = "WorkerDeadline"
        else:
            stopped_reason = stopped_reason or "cancelled"
        attempt = self.save_progress(attempt, identifier, root / "output", digest)
        dispatch_boundary("before_collection")
        report, files, raw = observation(root / "output", recipe, digest, stopped_reason,
                                         capture_limit=self.capture_limit)
        records = self.install(attempt, report, files, raw, recipe, harness)
        self.cleanup(key, identifier, records)

    def case_recipes(self):
        native_only = self.plan.get("options_reader") == NATIVE_OPTIONS
        for test in self.plan["tests"]:
            recipe = build_recipe(test, self.entries, native_only=native_only)
            if core_mib := self.plan.get("regression_worker", {}).get("core_mib"):
                recipe["core_bytes"] = core_mib * 1024 * 1024
            if self.capture_limit != BINARY_LIMIT:
                recipe["capture_limit"] = self.capture_limit
            yield test, recipe

    def run(self, run_key):
        run = get_run(self.store.records(), run_key)
        recipes = list(self.case_recipes())
        if run["data"]["state"] == "planned":
            started_at = datetime.now(timezone.utc).isoformat()
            run = update(run, {"state": "running", "started_at": started_at, "test_groups": sorted(self.plan.get("units", [])),
                               "worker_image": self.plan["image_id"]})
            self.store.commit("native-start:" + run_key, [run])
        for test, recipe in recipes:
            self.attempt([*run["key"], test["id"], "original"], recipe, test.get("driver", "regression"))
        records = self.store.records()
        attempts = [latest(records, "attempt", [*run["key"], test["id"], "original"]) for test, _ in recipes]
        verdicts = [attempt["data"]["status"] for attempt in attempts]
        complete = set(verdicts) <= {"passed", "failed"}
        state = "completed" if complete else "incomplete"
        finished = {"state": state, "totals": [len(attempts), verdicts.count("passed"), verdicts.count("failed")] if complete else None}
        run = get_run(records, run_key)
        if run["data"]["state"] == "running":
            self.store.commit("native-end:" + run_key, [update(run, finished)])
        return {"run_key": run_key, "run_id": identity("run", run["key"]), **finished,
                "attempts": [{"id": identity("attempt", item["key"]), "test": item["key"][2],
                              "status": item["data"]["status"], "tag": item["data"]["raw_tag"]} for item in attempts]}


def execute(store, run_key):
    if not RUN_KEY.fullmatch(run_key):
        fail("invalid_run_key", "Use the key of a prepared native run")
    with (store.root / (".native-harness-" + run_key + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("native_controller_busy", "This run already has an active native controller")
        record = get_run(store.records(), run_key)
        return NativeHarness(store, retained_plan(store, record["data"]["native_plan_id"])).run(run_key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("action", choices=("run", "cancel"))
    parser.add_argument("run_key")
    args = parser.parse_args(argv)
    store = Store(args.state_dir)
    try:
        result = (execute if args.action == "run" else request_cancel)(store, args.run_key)
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "native_harness_unavailable"),
                                    "message": str(exc)}}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
