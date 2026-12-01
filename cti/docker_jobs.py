"""Opt-in local Docker plans and submissions for the retained FT03 control."""

from datetime import datetime, timezone
import fcntl
from http import HTTPStatus
import json
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from threading import Event, Lock, Thread

from .api import APIError, Route, unique_keys
from .backends.docker import DockerWorker, LIMITS, PLATFORM, WorkerError
from .catalog import identity, not_found
from .ingest import Batch, PHASE0
from .records import StoreError
from .store import canonical, read_file, sha256
from .test_manager import DEFAULT_OPTIONS, completed_unit, run_arguments

CASE = "FT03"
UNIT = "Regression/FT03"
SOURCE = UNIT + "/Src/output_mismatch.c"
MASTER = UNIT + "/Masters/output_mismatch.out"
FILE = Path(SOURCE).name
TEST = UNIT + "/" + FILE
CAMPAIGN = "phase2-local-docker"
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
SUBMISSION_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
PLAN_ROUTE = re.compile(r"/v1/run-plans/([0-9a-f]{64})/submissions")
JOB_ROUTE = re.compile(r"/v1/jobs/([0-9a-f]{64})")


def unprocessable(message):
    return APIError(HTTPStatus.BAD_REQUEST, "invalid_request", message)


def unavailable(code, message):
    return APIError(HTTPStatus.SERVICE_UNAVAILABLE, code, message)


def load_docker_config(path):
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_size > 4096:
            raise ValueError
        data = json.loads(read_file(path), object_pairs_hook=unique_keys)
        if not isinstance(data, dict) or set(data) != {"image_id", "client_token"}:
            raise ValueError
        token = data["client_token"]
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError
        return DockerWorker(data["image_id"]), token
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Expected a private Docker configuration with a full image_id and a random client_token") from exc


class DockerJobs:
    def __init__(self, store, worker):
        if any(character in str(store.root.parent) for character in (",", "\r", "\n")):
            raise ValueError("Use a Docker work path without commas or line breaks")
        self.store = store
        self.worker = worker
        fixtures = PHASE0 / "legacy/fixtures/groups"
        self.inputs = {f"groups/{path}": read_file(fixtures / path)
                       for path in ("Regression/tmconfig", SOURCE, MASTER)}
        self.inputs["run.opt"] = DEFAULT_OPTIONS.encode()
        self.source = self.inputs[f"groups/{SOURCE}"]
        self.master = self.inputs[f"groups/{MASTER}"]
        plan = {
            "schema": "opencti.local-docker-plan/v1", "case": CASE, "test": TEST,
            "image_id": worker.image, "platform": PLATFORM, "execution_mode": "native",
            "limits": LIMITS.copy(),
            "input_sha256": sha256(canonical({path: sha256(raw) for path, raw in self.inputs.items()})),
            "baseline_sha256": sha256(self.master),
        }
        self.plan = {"id": sha256(canonical(plan)), **plan}
        self.baseline_id = "ft03-docker:" + plan["baseline_sha256"]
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
        job = JOB_ROUTE.fullmatch(path)
        if job:
            return Route(read=lambda: self.get(job[1]))
        return None

    def create_plan(self, body):
        if body != {"case": CASE}:
            raise unprocessable("Select the supported case with {\u0022case\u0022:\u0022FT03\u0022}")
        return dict(self.plan)

    def history(self):
        try:
            return {row["key"][1]: row["data"] for row in self.store.records()
                    if row["kind"] == "run" and row["key"][0] == CAMPAIGN}
        except (OSError, StoreError) as exc:
            raise unavailable("store_unavailable", "Cannot verify the result store") from exc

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
            run = self.history().get(job_id)
            if run is None:
                raise not_found()
            return self.status(run["docker_job"])

    def submit(self, plan_id, body):
        if plan_id != self.plan["id"]:
            raise not_found()
        key = body.get("submission_key")
        if set(body) != {"submission_key"} or not isinstance(key, str) or not SUBMISSION_KEY.fullmatch(key):
            raise unprocessable("Provide a submission_key of 1–64 letters, digits, underscores or hyphens")
        job_id = sha256(canonical([plan_id, key]))
        with self.lock:
            if self.stop.is_set():
                raise unavailable("controller_stopped", "The Docker controller is stopping")
            history = self.history()
            if job_id in history:
                return self.status(history[job_id]["docker_job"])
            if self.thread is not None and self.thread.is_alive():
                raise APIError(HTTPStatus.CONFLICT, "worker_busy", "The local Docker worker is busy")
            try:
                compiler = self.worker.preflight(job_id)
            except WorkerError as exc:
                raise unavailable(exc.code, str(exc)) from exc

            job = {
                "id": job_id, "plan_id": plan_id, "state": "running",
                "run_id": identity("run", [CAMPAIGN, job_id]),
                "attempt_id": identity("attempt", [CAMPAIGN, job_id, TEST, "original"]),
                "result_tag": None, "error": None,
            }
            run = {
                "label": f"FT03 · {job_id[:12]}", "state": "running", "totals": None,
                "started_at": datetime.now(timezone.utc).isoformat(), "order": len(history) + 1,
                "options": {"worker platform": PLATFORM, "execution mode": "native",
                            "worker image": self.worker.image},
                "compiler": compiler, "docker_job": job, "docker_plan": self.plan,
            }
            batch = Batch()
            digest = self.plan["baseline_sha256"]
            batch.add("campaign", [CAMPAIGN], {"label": "Phase 2 local Docker", "group": "local-execution"})
            batch.add("run", [CAMPAIGN, job_id], run)
            batch.add("test", [CAMPAIGN, TEST], {"label": TEST})
            batch.data(self.master)
            batch.add("baseline", [self.baseline_id], {"label": "FT03 original master", "sha256": digest}, [digest])
            batch.add("attempt", [CAMPAIGN, job_id, TEST, "original"], {
                "label": TEST, "status": "running", "category": "running", "preservation": "unavailable",
                "baseline_id": self.baseline_id,
            })
            try:
                self.store.commit(f"docker-submit:{job_id}", batch.records, batch.objects)
            except (OSError, StoreError) as exc:
                raise unavailable("store_unavailable", "Could not record the submission") from exc
            self.active = job_id
            self.thread = Thread(target=self.execute, args=(run,), name=f"opencti-docker-{job_id[:12]}")
            self.thread.start()
            return job

    def execute(self, run):
        job = {**run["docker_job"], "state": "incomplete"}
        tag, log = None, b""
        files = {"source.c": self.source, "expected.out": self.master}
        try:
            with tempfile.TemporaryDirectory(prefix="opencti-docker-", dir=self.store.root.parent) as directory:
                root = Path(directory)
                inputs, output = root / "input", root / "output"
                output.mkdir()
                for relative, raw in self.inputs.items():
                    path = inputs / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                if self.stop.is_set():
                    state, launcher, status = "cancelled", b"", None
                else:
                    status, launcher, state = self.worker.run(
                        job["id"], "run", ["/usr/bin/perl", *run_arguments(UNIT, [FILE])],
                        [(inputs, "/cti-input", True), (output, "/cti-output", False)],
                        timeout=LIMITS["timeout_seconds"], stop=self.stop,
                    )
                files["launcher.log"] = launcher
                if state != "exited" or status != 0:
                    job["state"] = state if state in ("cancelled", "timed_out") else "incomplete"
                    raise WorkerError(state if state != "exited" else "worker_failed",
                                      "Docker execution ended without a verified comparison")
                cases, log = completed_unit(output, UNIT, {Path(FILE).stem: FILE}, max_file_bytes=1024 * 1024)
                tag, captured = cases[TEST]
                files.update(captured)
                files["summary.log"] = log
                job["state"] = "completed"
                job["result_tag"] = tag
        except WorkerError as exc:
            job["error"] = {"code": exc.code, "message": str(exc)}
        except (OSError, ValueError, subprocess.SubprocessError):
            job["error"] = {"code": "result_unavailable", "message": "Could not collect the Test Manager result"}

        self.publish(run, job, files, log, tag)

    def publish(self, run, job, files, log, tag):
        batch = Batch()
        log_digest = batch.data(log or files.get("launcher.log", b""))
        seen = tag is not None
        passed = tag == "SuccessExec"
        status = ("passed" if passed else "failed") if seen else job["state"]
        key = [CAMPAIGN, job["id"], TEST, "original"]
        batch.add("run", key[:2], {
            **run, "state": "completed" if seen else "incomplete",
            "totals": [1, int(passed), int(not passed)] if seen else None,
            "log_digest": log_digest, "docker_job": job,
        }, [log_digest])
        batch.records[-1]["version"] = 2
        batch.add("attempt", key, {
            "label": TEST, "status": status, "category": status, "raw_tag": tag,
            "preservation": "inspection_only", "baseline_id": self.baseline_id,
        })
        batch.records[-1]["version"] = 2
        batch.artifact(key, files, missing=() if seen else ("summary.log",))
        self.store.commit(f"docker-collect:{job['id']}", batch.records, batch.objects)
