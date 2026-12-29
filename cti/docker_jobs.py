"""Opt-in local Docker plans and submissions for the retained FT03 control."""

from datetime import datetime, timezone
import errno
import fcntl
from http import HTTPStatus
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tarfile
import time
from threading import Event, Lock, Thread

from .api import APIError, Route, unique_keys
from .backends.docker import DockerWorker, LIMITS, PLATFORM, WorkerError
from .catalog import identity, not_found
from .docker_collection import diagnostic_files, verified_return
from .ingest import BINARY_LIMIT, Batch, PHASE0
from .records import SHA256, StoreError
from .snapshots import (EXECUTE, INPUT_ROOT, MAX_INPUT_BYTES, MOUNTS, OUTPUT_ROOT, Entry, archive_entries, file_bytes,
                        pack, read_regular, test_paths)
from .store import atomic_write, canonical, read_file, sha256, sync_dir
from .test_manager import DEFAULT_OPTIONS, run_arguments

CASE = "FT03"
TEST = "Regression/FT03/output_mismatch.c"
CAMPAIGN = "phase2-local-docker"
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
SUBMISSION_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
PLAN_ROUTE = re.compile(r"/v1/run-plans/([0-9a-f]{64})/submissions")
SNAPSHOT_ROUTE = re.compile(r"/v1/run-plans/([0-9a-f]{64})/snapshot")
JOB_ROUTE = re.compile(r"/v1/jobs/([0-9a-f]{64})(/cancel)?")
ACTIVE = {"pending", "running", "disconnected", "cancel_requested", "collecting"}
DISK_FULL = {errno.ENOSPC, errno.EDQUOT}


def dispatch_boundary(name):
    """Fault injection point for the restart acceptance checks."""


def invalid_request(message):
    return APIError(HTTPStatus.BAD_REQUEST, "invalid_request", message)


def unavailable(code, message):
    return APIError(HTTPStatus.SERVICE_UNAVAILABLE, code, message)


def load_docker_config(path):
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_size > 4096:
            raise ValueError
        data = json.loads(read_file(path), object_pairs_hook=unique_keys)
        if not isinstance(data, dict) or set(data) not in (
            {"image_id", "client_token"},
            {"image_id", "client_token", "inputs_archive", "approved_masters"},
        ):
            raise ValueError
        token = data["client_token"]
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError
        source = approvals = None
        if "inputs_archive" in data:
            if not isinstance(data["inputs_archive"], str):
                raise ValueError
            source = Path(data["inputs_archive"])
            approvals = data["approved_masters"]
            if not source.is_absolute() or not isinstance(approvals, dict) or not approvals:
                raise ValueError
            for test, digest in approvals.items():
                test_paths(test)
                if not isinstance(digest, str) or not SHA256.fullmatch(digest):
                    raise ValueError
        return DockerWorker(data["image_id"]), token, source, approvals
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Expected a private Docker configuration with a pinned image, random token, and approved archive inputs") from exc


class DockerJobs:
    def __init__(self, store, worker, source=None, approvals=None):
        if any(character in str(store.root) for character in (",", "\r", "\n")):
            raise ValueError("Use a Docker work path without commas or line breaks")
        self.store = store
        self.worker = worker
        self.source = source
        self.approvals = approvals
        self.lock = Lock()
        self.collection_errors = {}
        self.stop = Event()
        self.wake = Event()
        self.scope = sha256(canonical(str(store.root.resolve())))
        # Only one opt-in controller may dispatch from a store.
        self.owner_lock = (store.root / ".local-docker-controller.lock").open("a")
        try:
            fcntl.flock(self.owner_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.owner_lock.close()
            raise ValueError("The store already has an active local Docker controller") from exc
        self.thread = Thread(target=self.loop, name="opencti-docker-dispatch", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join()
        self.owner_lock.close()

    def resolve(self, path):
        if path == "/v1/run-plans":
            return Route(write=self.create_plan, json_body=True)
        plan = PLAN_ROUTE.fullmatch(path)
        if plan:
            return Route(write=lambda body: self.submit(plan[1], body), json_body=True)
        snapshot = SNAPSHOT_ROUTE.fullmatch(path)
        if snapshot:
            return Route(read=lambda: self.snapshot(snapshot[1]))
        job = JOB_ROUTE.fullmatch(path)
        if job and job[2]:
            return Route(write=lambda: self.request_cancel(job[1]))
        if job:
            return Route(read=lambda: self.get(job[1]))
        return None

    def create_plan(self, body):
        if body == {"case": CASE}:
            case, test = CASE, TEST
        elif set(body) == {"test"} and isinstance(body["test"], str):
            case, test = "regression", body["test"]
        else:
            raise invalid_request("Select FT03 or provide one exact regression test path")
        try:
            _, _, source, master = test_paths(test)
        except ValueError as exc:
            raise invalid_request(str(exc)) from exc
        allowed = {TEST} if self.approvals is None else self.approvals
        if test not in allowed:
            raise invalid_request("The selected test is unavailable in the local configuration")
        with self.lock:
            if self.stop.is_set():
                raise unavailable("controller_stopped", "The Docker controller is stopping")
            try:
                if self.source is None:
                    fixtures = PHASE0 / "legacy/fixtures"
                    inputs = {name: Entry(0o644, read_regular(fixtures / name, MAX_INPUT_BYTES))
                              for name in ("groups/Regression/tmconfig", source, master)}
                    inputs["run.opt"] = Entry(0o644, DEFAULT_OPTIONS.encode())
                    if sum(len(entry.data) for entry in inputs.values()) > MAX_INPUT_BYTES:
                        raise ValueError("Reference fixture exceeds the input size limit")
                else:
                    inputs = archive_entries(read_regular(self.source))
                file_bytes(inputs, source)
                file_bytes(inputs, "run.opt")
                baseline = sha256(file_bytes(inputs, master))
                if self.approvals is not None and self.approvals[test] != baseline:
                    raise WorkerError("baseline_not_approved", "The selected output master needs local approval")
                packet = pack(inputs)
            except WorkerError as exc:
                raise unavailable(exc.code, str(exc)) from exc
            except (OSError, ValueError, tarfile.TarError) as exc:
                raise unavailable("input_unavailable", "Could not capture the selected source, options and master") from exc

            plan = {
                "schema": "opencti.local-docker-plan/v1", "case": case, "test": test,
                "image_id": self.worker.image, "platform": PLATFORM, "execution_mode": "native",
                "limits": LIMITS.copy(), "input_sha256": sha256(packet), "baseline_sha256": baseline,
            }
            mounts = list(MOUNTS)
            plan = {"id": sha256(canonical([plan, mounts])), **plan}
            batch = Batch()
            digest = batch.data(packet)
            batch.add("pin", ["docker-plan:" + plan["id"]], {"sha256": digest, "plan": plan, "mounts": mounts})
            try:
                self.store.commit(f"docker-plan:{plan['id']}", batch.records, batch.objects)
            except (OSError, StoreError) as exc:
                raise unavailable("store_unavailable", "Could not retain the immutable inputs") from exc
            return plan

    def records(self):
        try:
            return self.store.records()
        except (OSError, StoreError, sqlite3.Error) as exc:
            raise unavailable("store_unavailable", "Cannot verify the result store") from exc

    @staticmethod
    def history(records):
        return {row["key"][1]: row for row in records
                if row["kind"] == "run" and row["key"][0] == CAMPAIGN}

    def retained_plan(self, plan_id, records):
        pin = next((row["data"] for row in records if row["kind"] == "pin"
                    and row["key"] == ["docker-plan:" + plan_id]), None)
        if pin is None:
            raise not_found()
        try:
            plan = pin["plan"]
            mounts = pin["mounts"]
            identity_data = {key: value for key, value in plan.items() if key != "id"}
            if (plan["id"] != plan_id or sha256(canonical([identity_data, mounts])) != plan_id
                    or pin["sha256"] != plan["input_sha256"]):
                raise ValueError("Invalid retained input identity")
            packet = self.store.read_object(pin["sha256"], max_bytes=BINARY_LIMIT)
            entries = archive_entries(packet)
            _, _, source, master = test_paths(plan["test"])
            file_bytes(entries, source)
            if sha256(file_bytes(entries, master)) != plan["baseline_sha256"]:
                raise ValueError("Invalid retained master")
            return plan, packet, entries, mounts
        except (OSError, KeyError, TypeError, ValueError, tarfile.TarError) as exc:
            raise unavailable("snapshot_unavailable", "The pinned input snapshot cannot be verified") from exc

    def snapshot(self, plan_id):
        plan, _, entries, mounts = self.retained_plan(plan_id, self.records())
        return self.snapshot_data(plan, entries, mounts)

    @staticmethod
    def snapshot_data(plan, entries, mounts):
        return {
            "schema": "opencti.local-docker-snapshot/v1", "plan_id": plan["id"],
            "input_sha256": plan["input_sha256"], "baseline_sha256": plan["baseline_sha256"],
            "image_id": plan["image_id"], "mounts": mounts,
            "entries": [
                {"path": path, "mode": entry.mode, "sha256": sha256(entry.data) if entry.data is not None else None}
                for path, entry in sorted(entries.items())
            ],
        }

    def status(self, run):
        job = run["docker_job"]
        if job["state"] in ACTIVE and run.get("docker_dispatch", {}).get("scope") != self.scope:
            return {**job, "state": "disconnected", "error": {
                "code": "controller_unavailable", "message": "The original dispatch store is unavailable",
            }}
        if job["state"] in ACTIVE and job["id"] in self.collection_errors:
            return {**job, "collection": {"state": "pending", "error": self.collection_errors[job["id"]]}}
        return job

    def get(self, job_id):
        with self.lock:
            row = self.history(self.records()).get(job_id)
            if row is None:
                raise not_found()
            return self.status(row["data"])

    def submit(self, plan_id, body):
        key = body.get("submission_key")
        if set(body) != {"submission_key"} or not isinstance(key, str) or not SUBMISSION_KEY.fullmatch(key):
            raise invalid_request("Provide a submission_key of 1–64 letters, digits, underscores or hyphens")
        job_id = sha256(canonical([plan_id, key]))
        with self.lock:
            if self.stop.is_set():
                raise unavailable("controller_stopped", "The Docker controller is stopping")
            records = self.records()
            history = self.history(records)
            if job_id in history:
                return self.status(history[job_id]["data"])
            for row in history.values():
                data = row["data"]
                dispatch = data.get("docker_dispatch", {})
                if dispatch.get("scope") != self.scope:
                    continue
                if dispatch["key"] == key:
                    raise APIError(HTTPStatus.CONFLICT, "submission_key_conflict",
                                   "The submission key is bound to another plan")
                if data["docker_job"]["state"] in ACTIVE:
                    raise APIError(HTTPStatus.CONFLICT, "worker_busy", "The local Docker worker is busy")
            plan, _, inputs, mounts = self.retained_plan(plan_id, records)
            if mounts != list(MOUNTS) or plan["limits"] != LIMITS:
                raise unavailable("snapshot_layout_unavailable", "The worker does not support the captured mount layout and limits")
            test = plan["test"]
            _, _, _, master_path = test_paths(test)
            master = file_bytes(inputs, master_path)
            baseline_id = "docker-master:" + plan["baseline_sha256"]
            worker = self.worker if self.worker.image == plan["image_id"] else DockerWorker(plan["image_id"])
            try:
                compiler = worker.preflight(job_id)
                engine = worker.engine_id()
            except WorkerError as exc:
                raise unavailable(exc.code, str(exc)) from exc

            job = {
                "id": job_id, "plan_id": plan_id, "state": "pending",
                "run_id": identity("run", [CAMPAIGN, job_id]),
                "attempt_id": identity("attempt", [CAMPAIGN, job_id, test, "original"]),
                "result_tag": None, "error": None, "execution": None,
                "collection": {"state": "waiting", "error": None},
            }
            run = {
                "label": f"{plan['case']} · {job_id[:12]}", "state": "pending", "totals": None,
                "started_at": datetime.now(timezone.utc).isoformat(), "order": len(history) + 1,
                "options": {"worker platform": PLATFORM, "execution mode": "native",
                            "worker image": plan["image_id"]},
                "compiler": compiler, "docker_job": job, "docker_plan": plan,
                "docker_dispatch": {"scope": self.scope, "key": key, "engine": engine, "container_id": None,
                                    "deadline": None, "stop_reason": None, "cleanup_pending": False},
            }
            batch = Batch()
            digest = plan["baseline_sha256"]
            batch.add("campaign", [CAMPAIGN], {"label": "Phase 2 local Docker", "group": "local-execution"})
            batch.add("run", [CAMPAIGN, job_id], run)
            batch.add("test", [CAMPAIGN, test], {"label": test})
            batch.data(master)
            batch.add("baseline", [baseline_id], {"label": "Captured output master", "sha256": digest}, [digest])
            batch.add("attempt", [CAMPAIGN, job_id, test, "original"], {
                "label": test, "status": "pending", "category": "pending", "preservation": "unavailable",
                "baseline_id": baseline_id,
            })
            try:
                self.store.commit(f"docker-submit:{job_id}", batch.records, batch.objects)
            except (OSError, StoreError) as exc:
                raise unavailable("store_unavailable", "Could not record the submission") from exc
            self.wake.set()
            return job

    def request_cancel(self, job_id):
        with self.lock:
            row = self.history(self.records()).get(job_id)
            if row is None:
                raise not_found()
            run = row["data"]
            job = run["docker_job"]
            if job["state"] not in ACTIVE or job["state"] == "collecting":
                return self.status(run)
            dispatch = run.get("docker_dispatch")
            if not dispatch or dispatch["scope"] != self.scope:
                raise unavailable("controller_unavailable", "Cancellation requires the original dispatch store")
            if dispatch["stop_reason"] is None:
                job = self.transition(row, "cancel_requested", stop_reason="cancelled")
            self.wake.set()
            return job

    def transition(self, row, state, error=None, *, job_fields=None, **changes):
        old = row["data"]
        job = {**old["docker_job"], "state": state, "error": error}
        if job_fields:
            job.update(job_fields)
        data = {**old, "docker_job": job, "docker_dispatch": {**old["docker_dispatch"], **changes}}
        if state in ACTIVE:
            data["state"] = state
        if data != old:
            batch = Batch()
            batch.add("run", row["key"], data, row["objects"])
            batch.records[-1]["version"] = row["version"] + 1
            self.store.commit(f"docker-job:{job['id']}:{row['version'] + 1}", batch.records, batch.objects)
        return job

    def loop(self):
        retry = True
        while not self.stop.is_set():
            self.wake.wait(0.25 if retry else None)
            self.wake.clear()
            if self.stop.is_set():
                break
            dispatch_boundary("before_poll")
            try:
                with self.lock:
                    if self.stop.is_set():
                        return
                    records = self.records()
                    pending = [
                        row for row in self.history(records).values()
                        if row["data"].get("docker_dispatch", {}).get("scope") == self.scope
                        and (row["data"]["docker_job"]["state"] in ACTIVE
                             or self.cleanup_pending(row["data"]))
                    ]
                    retry = bool(pending)
                    for row in pending:
                        try:
                            self.reconcile(row, records)
                        except WorkerError as exc:
                            if row["data"]["docker_job"]["state"] in ACTIVE:
                                dispatch = row["data"]["docker_dispatch"]
                                state = "cancel_requested" if dispatch["stop_reason"] == "cancelled" else "disconnected"
                                self.transition(row, state, {"code": exc.code, "message": str(exc)})
                        except (OSError, StoreError, sqlite3.Error) as exc:
                            job = row["data"]["docker_job"]
                            disk_full = ((isinstance(exc, OSError) and exc.errno in DISK_FULL)
                                         or (isinstance(exc, sqlite3.Error) and str(exc) == "database or disk is full"))
                            if job["state"] in ACTIVE and disk_full:
                                self.collection_errors[job["id"]] = {
                                    "code": "collection_storage_full", "message": "Artifact storage is full. The spool is retained.",
                                }
                            elif job["state"] == "collecting":
                                self.collection_errors[job["id"]] = {
                                    "code": "collection_store_unavailable", "message": "The artifact store could not install the collection.",
                                }
            except (OSError, StoreError, sqlite3.Error, APIError):
                # Preserve the acknowledged state while its store is unavailable.
                retry = True

    def workspace(self, job_id, packet=None):
        root = self.store.root / "docker-work" / job_id
        for path in (root.parent, root, root / "input", root / "output"):
            if packet is not None:
                path.mkdir(mode=0o700, exist_ok=True)
            if path.is_symlink() or not path.is_dir():
                raise WorkerError("staging_unavailable", "The retained private work directory is unavailable")
        if packet is not None:
            staged = root / "input/inputs.tar"
            if staged.is_symlink():
                raise WorkerError("staging_unavailable", "The staged input packet is unsafe")
            if not staged.exists():
                atomic_write(staged, packet)
            elif read_regular(staged) != packet:
                raise WorkerError("staging_unavailable", "The staged input packet changed")
        return root

    @staticmethod
    def cleanup_pending(run):
        return (run["docker_dispatch"]["cleanup_pending"]
                and run["docker_job"].get("collection", {}).get("state") == "acknowledged")

    @staticmethod
    def capture(root, worker, container):
        for name, data in zip(("launcher.stdout", "launcher.stderr"), worker.logs(container)):
            target = root / name
            if data and (not target.exists() or read_regular(target) != data):
                atomic_write(target, data)

    def reconcile(self, row, records):
        run = row["data"]
        job = run["docker_job"]
        dispatch = run["docker_dispatch"]
        if job["state"] == "collecting":
            self.collect(row, records)
            return
        if self.cleanup_pending(run):
            self.cleanup(row, records)
            return
        reason, identifier = dispatch["stop_reason"], dispatch["container_id"]
        plan = run["docker_plan"]
        worker = self.worker if self.worker.image == plan["image_id"] else DockerWorker(plan["image_id"])
        name = f"opencti-run-{self.scope[:16]}-{job['id']}"
        if worker.engine_id() != dispatch["engine"]:
            raise WorkerError("docker_disconnected", "The original Docker engine is unavailable")
        container = worker.inspect(name, job["id"], self.scope, identifier)
        if container is None:
            if identifier is not None:
                self.begin_collection(row, "incomplete", error={
                    "code": "worker_lost", "message": "The bound Docker container is missing",
                })
            elif reason is not None:
                self.begin_collection(row, reason)
            else:
                _, packet, _, mounts = self.retained_plan(plan["id"], records)
                if mounts != list(MOUNTS) or plan["limits"] != LIMITS:
                    raise WorkerError("snapshot_layout_unavailable", "The captured worker layout is unavailable")
                root = self.workspace(job["id"], packet)
                unit, filename, _, master = test_paths(plan["test"])
                args = run_arguments(unit, [filename], input_root=INPUT_ROOT, output_root=OUTPUT_ROOT,
                                     use_real_workdir=True)
                comparison = f"work/{unit}/{Path(filename).stem}.out.master"
                command = ["/bin/bash", "-ec", EXECUTE, "opencti", f"{INPUT_ROOT}/{master}",
                           comparison, "/usr/bin/python3", *args]
                dispatch_boundary("before_create")
                worker.create(name, job["id"], self.scope, command,
                              [(root / "input", "/cti-input", True), (root / "output", "/cti-output", False)],
                              plan["limits"]["timeout_seconds"])
                dispatch_boundary("after_create")
            return
        if identifier is None:
            if container.state != "created":
                raise WorkerError("worker_identity_unverified", "An unbound worker already has start history")
            self.transition(row, "cancel_requested" if reason else "pending", container_id=container.id)
            return
        root = self.workspace(job["id"])
        if container.state != "created":
            self.capture(root, worker, container)
        if container.state in ("exited", "dead"):
            if container.state == "exited" and container.exit_code == 0:
                self.begin_collection(row, "completed", container.exit_code)
            elif reason is not None or container.exit_code == 124:
                self.begin_collection(row, reason or "timed_out", container.exit_code)
            else:
                self.begin_collection(row, "incomplete", container.exit_code, {
                    "code": "worker_failed", "message": "Docker exited without a verified comparison",
                })
            return
        deadline = dispatch["deadline"]
        if reason is None and deadline is not None and time.time() >= deadline:
            self.transition(row, job["state"], stop_reason="timed_out")
            return
        if reason is not None:
            if container.state == "created":
                self.begin_collection(row, reason)
            else:
                worker.stop(container)
            return
        if container.state == "created":
            if deadline is None:
                self.transition(row, "pending", deadline=time.time() + plan["limits"]["timeout_seconds"])
                return
            worker.start(container)
            dispatch_boundary("after_start")
        else:
            self.transition(row, "running")

    def begin_collection(self, row, state, exit_code=None, error=None):
        self.transition(row, "collecting", job_fields={
            "execution": {"state": state, "exit_code": exit_code, "error": error},
            "collection": {"state": "pending", "error": None},
        })
        dispatch_boundary("before_collection")

    def collect(self, row, records):
        run = row["data"]
        job = run["docker_job"].copy()
        execution = job["execution"]
        job["state"] = execution["state"]
        job["error"] = execution["error"]
        plan, _, entries, mounts = self.retained_plan(job["plan_id"], records)
        unit, filename, source, master = test_paths(plan["test"])
        files = {
            "source" + Path(filename).suffix: file_bytes(entries, source),
            "expected.out": file_bytes(entries, master),
            "snapshot.json": canonical(self.snapshot_data(plan, entries, mounts)),
        }
        if "source.patch" in entries:
            files["source.patch"] = file_bytes(entries, "source.patch")
        raw = error = None
        root = self.store.root / "docker-work" / job["id"]
        try:
            if root.exists() or root.is_symlink():
                root = self.workspace(job["id"])
                diagnostics, error = diagnostic_files(root)
                files.update(diagnostics)
            if execution["state"] == "completed" and error is None:
                job["result_tag"], captured, raw = verified_return(root, unit, filename, files["expected.out"])
                files.update(captured)
        except WorkerError as exc:
            error = {"code": exc.code, "message": str(exc)}
        if execution["state"] == "incomplete":
            error = error or execution["error"]
            launcher_errors = files.get("launcher.stderr", b"")
            if b"No space left on device" in launcher_errors or b"Disk quota exceeded" in launcher_errors:
                error = {"code": "collection_storage_full", "message": "The worker could not seal its result because storage is full."}
        if error:
            job["state"] = "incomplete"
            job["error"] = error
        job["collection"] = {"state": "incomplete" if error else "acknowledged", "error": error}
        self.publish(row, job, files, raw)
        self.collection_errors.pop(job["id"], None)
        if job["collection"]["state"] == "acknowledged":
            dispatch_boundary("after_collection")
            try:
                latest = self.records()
                self.cleanup(self.history(latest)[job["id"]], latest)
            except (WorkerError, OSError, StoreError, sqlite3.Error, APIError):
                # The acknowledgement remains durable while owned cleanup is retried.
                return

    def publish(self, row, job, files, raw):
        run = row["data"]
        batch = Batch()
        log_digest = batch.data(files.get("summary.log") or b"\n".join(files.get(name, b"")
                                                                     for name in ("launcher.stdout", "launcher.stderr")))
        tag = job["result_tag"]
        seen = tag is not None
        passed = tag == "SuccessExec"
        acknowledged = job["collection"]["state"] == "acknowledged"
        status = ("passed" if passed else "failed") if seen else job["state"]
        plan = run["docker_plan"]
        key = [CAMPAIGN, job["id"], plan["test"], "original"]
        batch.add("run", key[:2], {
            **run, "state": "completed" if seen else "incomplete",
            "totals": [1, int(passed), int(not passed)] if seen else None,
            "log_digest": log_digest, "docker_job": job,
            "docker_dispatch": {**run["docker_dispatch"], "cleanup_pending": acknowledged},
        }, [log_digest])
        batch.records[-1]["version"] = row["version"] + 1
        batch.add("attempt", key, {
            "label": plan["test"], "status": status, "category": status, "raw_tag": tag,
            "preservation": "inspection_only", "baseline_id": "docker-master:" + plan["baseline_sha256"],
        })
        batch.records[-1]["version"] = 2
        batch.artifact(key, files, missing=() if acknowledged else ("summary.log",), mounts=MOUNTS,
                       requirements=({"name": "Pinned Docker worker", "image_id": plan["image_id"]},))
        if acknowledged and not seen:
            batch.records[-1]["data"]["entries"].append({"path": "summary.log", "required": False, "sha256": None})
        roles = {"inputs.tar": plan["input_sha256"], "expected.out": plan["baseline_sha256"]}
        roles.update({name: sha256(data) for name, data in files.items() if name.endswith(".sh")})
        if raw is not None:
            roles["results.tar"] = batch.data(raw)
        batch.add("pin", ["docker-retention:" + job["id"]], {"sha256": plan["input_sha256"], "roles": roles}, roles.values())
        batch.add("collection", key, {**job["collection"], "manifest_version": 1})
        self.store.commit(f"docker-collect:{job['id']}", batch.records, batch.objects)

    def cleanup(self, row, records):
        run = row["data"]
        job, dispatch = run["docker_job"], run["docker_dispatch"]
        key = [*row["key"], run["docker_plan"]["test"], "original"]
        ack = next((item for item in reversed(records) if item["kind"] == "collection" and item["key"] == key), None)
        pinned = any(item["kind"] == "pin" and item["key"] == ["docker-retention:" + job["id"]] for item in records)
        if ack is None or ack["data"]["state"] != "acknowledged" or not pinned:
            raise StoreError("owned cleanup requires a verified collection acknowledgement")
        identifier = dispatch["container_id"]
        if identifier:
            plan = run["docker_plan"]
            worker = self.worker if self.worker.image == plan["image_id"] else DockerWorker(plan["image_id"])
            if worker.engine_id() != dispatch["engine"]:
                raise WorkerError("docker_disconnected", "The original Docker engine is unavailable")
            name = f"opencti-run-{self.scope[:16]}-{job['id']}"
            container = worker.inspect(name, job["id"], self.scope, identifier)
            if container is not None:
                worker.remove(container)
        root = self.store.root / "docker-work" / job["id"]
        if root.parent.is_symlink() or root.is_symlink():
            raise StoreError("the owned spool path must be a real directory")
        if root.exists():
            shutil.rmtree(root)
            sync_dir(root.parent)
        self.transition(row, job["state"], job["error"], cleanup_pending=False)
        self.collection_errors.pop(job["id"], None)
