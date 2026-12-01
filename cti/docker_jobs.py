"""Opt-in local Docker plans and submissions for the retained FT03 control."""

from datetime import datetime, timezone
import fcntl
from http import HTTPStatus
import json
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
from threading import Event, Lock, Thread

from .api import APIError, Route, unique_keys
from .backends.docker import DockerWorker, LIMITS, PLATFORM, WorkerError
from .catalog import identity, not_found
from .ingest import BINARY_LIMIT, Batch, PHASE0, archive_files
from .records import SHA256, StoreError
from .snapshots import (EXECUTE, INPUT_ROOT, MAX_INPUT_BYTES, MOUNTS, OUTPUT_ROOT, Entry, archive_entries, file_bytes,
                        pack, read_regular, test_paths)
from .store import canonical, read_file, sha256
from .test_manager import DEFAULT_OPTIONS, completed_archive, run_arguments

CASE = "FT03"
TEST = "Regression/FT03/output_mismatch.c"
CAMPAIGN = "phase2-local-docker"
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
SUBMISSION_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
PLAN_ROUTE = re.compile(r"/v1/run-plans/([0-9a-f]{64})/submissions")
SNAPSHOT_ROUTE = re.compile(r"/v1/run-plans/([0-9a-f]{64})/snapshot")
JOB_ROUTE = re.compile(r"/v1/jobs/([0-9a-f]{64})")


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
        if any(character in str(store.root.parent) for character in (",", "\r", "\n")):
            raise ValueError("Use a Docker work path without commas or line breaks")
        self.store = store
        self.worker = worker
        self.source = source
        self.approvals = approvals
        self.lock = Lock()
        self.stop = Event()
        self.thread = self.active = None
        # Only one opt-in controller may dispatch from a store.
        self.owner_lock = (store.root / ".local-docker-controller.lock").open("a")
        try:
            fcntl.flock(self.owner_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.owner_lock.close()
            raise ValueError("The store already has an active local Docker controller") from exc

    def close(self):
        with self.lock:
            self.stop.set()
            thread = self.thread
        if thread is not None:
            thread.join()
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
        except (OSError, StoreError) as exc:
            raise unavailable("store_unavailable", "Cannot verify the result store") from exc

    @staticmethod
    def history(records):
        return {row["key"][1]: row["data"] for row in records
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

    def status(self, original):
        state = original["state"]
        if state == "running" and (
            self.active != original["id"] or self.thread is None or not self.thread.is_alive()
        ):
            return {**original, "state": "disconnected",
                    "error": {"code": "controller_stopped", "message": "The original controller is unavailable"}}
        return original

    def get(self, job_id):
        with self.lock:
            run = self.history(self.records()).get(job_id)
            if run is None:
                raise not_found()
            return self.status(run["docker_job"])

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
                return self.status(history[job_id]["docker_job"])
            if self.thread is not None and self.thread.is_alive():
                raise APIError(HTTPStatus.CONFLICT, "worker_busy", "The local Docker worker is busy")
            plan, packet, inputs, mounts = self.retained_plan(plan_id, records)
            if mounts != list(MOUNTS) or plan["limits"] != LIMITS:
                raise unavailable("snapshot_layout_unavailable", "The worker does not support the captured mount layout and limits")
            test = plan["test"]
            _, _, _, master_path = test_paths(test)
            master = file_bytes(inputs, master_path)
            baseline_id = "docker-master:" + plan["baseline_sha256"]
            worker = self.worker if self.worker.image == plan["image_id"] else DockerWorker(plan["image_id"])
            try:
                compiler = worker.preflight(job_id)
            except WorkerError as exc:
                raise unavailable(exc.code, str(exc)) from exc

            job = {
                "id": job_id, "plan_id": plan_id, "state": "running",
                "run_id": identity("run", [CAMPAIGN, job_id]),
                "attempt_id": identity("attempt", [CAMPAIGN, job_id, test, "original"]),
                "result_tag": None, "error": None,
            }
            run = {
                "label": f"{plan['case']} · {job_id[:12]}", "state": "running", "totals": None,
                "started_at": datetime.now(timezone.utc).isoformat(), "order": len(history) + 1,
                "options": {"worker platform": PLATFORM, "execution mode": "native",
                            "worker image": plan["image_id"]},
                "compiler": compiler, "docker_job": job, "docker_plan": plan,
            }
            batch = Batch()
            digest = plan["baseline_sha256"]
            batch.add("campaign", [CAMPAIGN], {"label": "Phase 2 local Docker", "group": "local-execution"})
            batch.add("run", [CAMPAIGN, job_id], run)
            batch.add("test", [CAMPAIGN, test], {"label": test})
            batch.data(master)
            batch.add("baseline", [baseline_id], {"label": "Captured output master", "sha256": digest}, [digest])
            batch.add("attempt", [CAMPAIGN, job_id, test, "original"], {
                "label": test, "status": "running", "category": "running", "preservation": "unavailable",
                "baseline_id": baseline_id,
            })
            try:
                self.store.commit(f"docker-submit:{job_id}", batch.records, batch.objects)
            except (OSError, StoreError) as exc:
                raise unavailable("store_unavailable", "Could not record the submission") from exc
            self.active = job_id
            self.thread = Thread(target=self.execute, args=(run, worker, packet, inputs, baseline_id), name=f"opencti-docker-{job_id[:12]}")
            self.thread.start()
            return job

    def execute(self, run, worker, packet, entries, baseline_id):
        plan = run["docker_plan"]
        unit, filename, source, master = test_paths(plan["test"])
        job = {**run["docker_job"], "state": "incomplete"}
        tag, log = None, b""
        files = {
            "source" + Path(filename).suffix: file_bytes(entries, source),
            "expected.out": file_bytes(entries, master),
            "snapshot.json": canonical(self.snapshot_data(plan, entries, list(MOUNTS))),
        }
        if "source.patch" in entries:
            files["source.patch"] = file_bytes(entries, "source.patch")
        try:
            with tempfile.TemporaryDirectory(prefix="opencti-docker-", dir=self.store.root.parent) as directory:
                root = Path(directory)
                inputs, output = root / "input", root / "output"
                output.mkdir()
                inputs.mkdir()
                (inputs / "inputs.tar").write_bytes(packet)
                if self.stop.is_set():
                    state, launcher, status = "cancelled", b"", None
                else:
                    args = run_arguments(unit, [filename], input_root=INPUT_ROOT, output_root=OUTPUT_ROOT)
                    comparison = f"work/{unit}/{Path(filename).stem}.out.master"
                    command = ["/bin/bash", "-ec", EXECUTE, "opencti", f"{INPUT_ROOT}/{master}",
                               comparison, "/usr/bin/perl", *args]
                    status, launcher, state = worker.run(
                        job["id"], "run", command,
                        [(inputs, "/cti-input", True), (output, "/cti-output", False)],
                        timeout=plan["limits"]["timeout_seconds"], stop=self.stop,
                    )
                files["launcher.log"] = launcher
                if state != "exited" or status != 0:
                    job["state"] = state if state in ("cancelled", "timed_out") else "incomplete"
                    raise WorkerError(state if state != "exited" else "worker_failed",
                                      "Docker execution ended without a verified comparison")
                returned = archive_files(read_regular(output / "results.tar"))
                verdict, captured, log = completed_archive(returned, unit, filename)
                if verdict in ("SuccessExec", "DiffPgmOut") and returned.get("used-master.out") != files["expected.out"]:
                    raise WorkerError("baseline_unverified", "Test Manager did not use the approved captured master")
                tag = verdict
                files.update(captured)
                files["summary.log"] = log
                job["state"] = "completed"
                job["result_tag"] = tag
        except WorkerError as exc:
            job["error"] = {"code": exc.code, "message": str(exc)}
        except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError):
            job["error"] = {"code": "result_unavailable", "message": "Could not collect the Test Manager result"}

        self.publish(run, job, files, log, tag, baseline_id)

    def publish(self, run, job, files, log, tag, baseline_id):
        batch = Batch()
        log_digest = batch.data(log or files.get("launcher.log", b""))
        seen = tag is not None
        passed = tag == "SuccessExec"
        status = ("passed" if passed else "failed") if seen else job["state"]
        plan = run["docker_plan"]
        key = [CAMPAIGN, job["id"], plan["test"], "original"]
        batch.add("run", key[:2], {
            **run, "state": "completed" if seen else "incomplete",
            "totals": [1, int(passed), int(not passed)] if seen else None,
            "log_digest": log_digest, "docker_job": job,
        }, [log_digest])
        batch.records[-1]["version"] = 2
        batch.add("attempt", key, {
            "label": plan["test"], "status": status, "category": status, "raw_tag": tag,
            "preservation": "inspection_only", "baseline_id": baseline_id,
        })
        batch.records[-1]["version"] = 2
        batch.artifact(key, files, missing=() if seen else ("summary.log",), mounts=MOUNTS,
                       requirements=({"name": "Pinned Docker worker", "image_id": plan["image_id"]},))
        self.store.commit(f"docker-collect:{job['id']}", batch.records, batch.objects)
