"""Host side of the local Java dTM provider. Only dispatch receipts cross into Docker."""

from hashlib import sha256
from threading import Thread
import time

from . import dtm_pilot
from .api import APIError
from .dtm_files import agrees, read
from .ingest import row
from .native_catalog import NATIVE_OPTIONS, prepare
from .native_harness import execute, get_run, request_cancel
from .worker_checks import check

TARGET = "java-dtm"
LABEL = "Java dTM · Local ARM64 Docker"
PLATFORM = "linux/arm64"
HEARTBEAT_SECONDS = 15


def eligible(plan):
    return (plan.get("options_reader") == NATIVE_OPTIONS and plan.get("platform") == PLATFORM
            and plan.get("regression_worker") is not None
            and all(test.get("driver", "regression") == "regression" for test in plan["tests"]))


def scheduler_ticket(job):
    return sha256(job["run_id"].encode("ascii")).hexdigest()[:32]


class DtmQueue:
    def __init__(self, store, root):
        dtm_pilot.private_directory(root)
        self.store = store
        self.root = root
        self.workers = {}

    def heartbeat(self):
        try:
            path = self.root / "scheduler.json"
            data = read(path)
            if (not dtm_pilot.TICKET.fullmatch(data["generation"]) or type(data["slots"]) is not int
                    or not 1 <= data["slots"] <= 4 or abs(time.time() - path.stat().st_mtime) > HEARTBEAT_SECONDS):
                return None
            return data
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def readiness(self):
        scheduler = self.heartbeat()
        if scheduler is None:
            return check("blocked", "dtm_scheduler_unavailable", "Start the isolated Java dTM scheduler for this spool.")
        return check("eligible", "dtm_recipe", f"Registered ARM64 regression plan. Java dTM has {scheduler['slots']} slots.")

    def machine(self, live):
        return {"id": TARGET, "label": LABEL, "platform": PLATFORM,
                "unavailable": "Requires a qualified ARM64 native regression plan and an active Java dTM scheduler.",
                "status": self.readiness(),
                **({"probe_url": "/v1/test-launch/probe-dtm"} if live else {})}

    def ticket_dir(self, job):
        return self.root / ("job-" + scheduler_ticket(job))

    def observation(self, job):
        directory = self.ticket_dir(job)
        try:
            observation = read(directory / "status.json")
            if observation.get("run_id") != job["run_id"]:
                raise StoreError("dTM observation belongs to another run")
            return observation
        except FileNotFoundError:
            return {}

    def status(self, job, state):
        try:
            observation = self.observation(job)
        except (OSError, ValueError):
            observation = {"state": "unknown"}
        scheduler = observation.get("state")
        if state in {"queued", "planned", "running", "cancelling"}:
            if scheduler in {"cancelled", "unknown", "error"}:
                state = scheduler
            elif scheduler == "cancel_requested":
                state = "cancelling"
            elif (observation.get("generation")
                  and (self.heartbeat() or {}).get("generation") != observation["generation"]):
                state = "unknown"
        if state == "incomplete" and scheduler == "cancel_requested":
            state = "cancelled"
        return {"state": state, "observed": scheduler, "scheduler_job": observation.get("task"),
                "message": observation.get("message") if state in {"unknown", "error"} else None}

    def advance(self, job, cancel_requested, run):
        self.workers = {key: thread for key, thread in self.workers.items() if thread.is_alive()}
        directory = self.ticket_dir(job)
        if not directory.exists():
            directory.mkdir(mode=0o700, exist_ok=True)
        dtm_pilot.private_directory(directory)
        agrees(directory / "request.json", {"run_id": job["run_id"]})
        if cancel_requested:
            agrees(directory / "cancel", True)
        if (directory / "done.json").exists():
            return
        observation = self.observation(job)
        if run and run["state"] in {"completed", "incomplete"}:
            agrees(directory / "done.json", {"run_id": job["run_id"]})
            return
        scheduler = self.heartbeat()
        if (not scheduler or observation.get("generation") != scheduler["generation"]
                or observation.get("state") not in {"assigned", "cancel_requested"}
                or not (directory / "assigned").is_file()):
            return
        if job["run_id"] not in self.workers:
            if len(self.workers) >= scheduler["slots"]:
                return
            thread = Thread(target=self.run, args=(job, directory, observation["state"] == "cancel_requested"),
                            daemon=True, name=f"opencti-dtm-{job['run_id'][:10]}")
            self.workers[job["run_id"]] = thread
            thread.start()
        elif observation["state"] == "cancel_requested" and run:
            request_cancel(self.store, job["run_key"])

    def run(self, job, directory, cancel_requested):
        try:
            try:
                get_run(self.store.records(), job["run_key"])
            except ValueError as exc:
                if getattr(exc, "code", None) != "unknown_run":
                    raise
                prepare(self.store, job["plan_id"], job["run_key"])
            if cancel_requested:
                request_cancel(self.store, job["run_key"])
            execute(self.store, job["run_key"])
            agrees(directory / "done.json", {"run_id": job["run_id"]})
        except (OSError, ValueError) as exc:
            if getattr(exc, "code", None) not in {"native_controller_busy", "docker_disconnected"}:
                # Release the Java slot while preserving the partial native journal.
                key = "web-test-launch:error:" + job["run_key"]
                self.store.commit(key, [row("annotation", [key], {"message": str(exc)})])
                agrees(directory / "done.json", {"run_id": job["run_id"]})

    def probe(self, compiler, launcher):
        status = self.readiness()
        if status["state"] != "eligible":
            return {"connection": status, "status": status}
        if (TARGET, compiler) not in launcher.available()[0]:
            raise APIError(400, "unknown_profile", "Choose a registered ARM64 dTM worker image.")
        return launcher.probe_local({"compiler": compiler})
