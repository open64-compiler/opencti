"""Durable per-user reservation journal and scheduler reconciliation."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import sqlite3
import sys
import time

from .protocol import RESPONSE, RequestError, load_profile, validate_request
from .slurm import FINISHING, QUEUED, RUNNING, TERMINAL, LaunchRejected, Slurm, SlurmUnavailable, state_code

FRESH_FOR = timedelta(seconds=60)


def now():
    return datetime.now(timezone.utc)


def snapshot(profile, reservation_id):
    return {
        "profile": profile, "reservation_id": reservation_id, "state": "submitting",
        "allocation": "unconfirmed", "cancel_requested": False,
        "slurm": None, "observation": "none", "last_observed_at": None, "logs": None,
    }


def authorize_job(job, profile):
    if job["time_minutes"] > profile["max_time_minutes"]:
        raise RequestError("policy_rejected", "requested time exceeds the profile limit")
    root = Path(profile["staging_root"])
    try:
        work = Path(job["work_dir"]).resolve(strict=True)
        executable = Path(job["argv"][0]).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise RequestError("policy_rejected", "staged workspace or executable is unavailable") from exc
    if root not in work.parents or root not in executable.parents:
        raise RequestError("forbidden", "workspace and executable must be under the staging root")
    if not work.is_dir() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise RequestError("policy_rejected", "expected a staged directory and an executable file")
    return {**job, "work_dir": str(work), "argv": [str(executable), *job["argv"][1:]]}


class Service:
    def __init__(self, config, directory):
        self.config = config
        self.directory = directory
        self.uid = os.getuid()
        self.user = pwd.getpwuid(self.uid).pw_name
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        metadata = self.directory.stat()
        if metadata.st_uid != self.uid or metadata.st_mode & 0o077 or self.directory.is_symlink():
            raise PermissionError("reservation state directory must be owned by the current user and private")
        self.db = sqlite3.connect(directory / "reservations.sqlite3", timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS reservation (
                profile TEXT NOT NULL,
                id TEXT NOT NULL,
                created TEXT NOT NULL,
                data TEXT NOT NULL,
                PRIMARY KEY (profile, id)
            );
            CREATE TABLE IF NOT EXISTS transition (
                seq INTEGER PRIMARY KEY,
                profile TEXT NOT NULL,
                id TEXT NOT NULL,
                at TEXT NOT NULL,
                action TEXT NOT NULL,
                snapshot TEXT NOT NULL
            );
        """)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def lookup(self, profile, reservation_id):
        row = self.db.execute(
            "SELECT data FROM reservation WHERE profile = ? AND id = ?", (profile, reservation_id)
        ).fetchone()
        return json.loads(row["data"]) if row else None

    def store(self, row, action):
        event = row["snapshot"]
        profile, reservation_id = event["profile"], event["reservation_id"]
        self.db.execute(
            """INSERT INTO reservation (profile, id, created, data) VALUES (?, ?, ?, ?)
               ON CONFLICT(profile, id) DO UPDATE SET data=excluded.data""",
            (profile, reservation_id, row["created"], json.dumps(row)),
        )
        if action:
            self.db.execute(
                "INSERT INTO transition (profile, id, at, action, snapshot) VALUES (?, ?, ?, ?, ?)",
                (profile, reservation_id, now().isoformat(), action, json.dumps(event)),
            )

    def rows(self, profile=None):
        if profile is None:
            cursor = self.db.execute("SELECT data FROM reservation ORDER BY created")
        else:
            cursor = self.db.execute("SELECT data FROM reservation WHERE profile = ? ORDER BY created", (profile,))
        return [json.loads(record["data"]) for record in cursor]

    def request(self, request):
        request = validate_request(request)
        profile, operation = request["profile"], request["operation"]
        response = {"schema": RESPONSE, "ok": True, "operation": operation}
        if operation == "list":
            response["reservations"] = [
                self.public(row) for row in self.rows(profile) if row["snapshot"]["allocation"] != "released"
            ]
            return response

        reservation_id = request["reservation_id"]
        with self.transaction():
            row = self.lookup(profile, reservation_id)
            if operation == "submit":
                row = self.accept(profile, reservation_id, request["job"], row)
            elif row is None:
                raise RequestError("not_found", "reservation was not found for this user and profile")
            elif operation == "cancel":
                event = row["snapshot"]
                if event["allocation"] != "released" and not event["cancel_requested"]:
                    event["cancel_requested"] = True
                    if row["dispatch"] == "pending":
                        event.update(state="cancelled", allocation="released")
                    self.store(row, "cancel_requested")
            response["reservation"] = self.public(row)
        return response

    def accept(self, profile, reservation_id, job, row):
        if row is not None:
            if row["request_job"] != job:
                raise RequestError("id_conflict", "reservation ID was already used with a different job")
            return row
        settings = load_profile(self.config, profile)
        row = {
            "created": now().isoformat(), "request_job": job,
            "job": authorize_job(job, settings), "settings": settings,
            "token": "opencti-" + hashlib.sha256(
                f"{self.uid}/{profile}/{reservation_id}".encode()
            ).hexdigest()[:32],
            "dispatch": "pending", "cancel_sent": False, "snapshot": snapshot(profile, reservation_id),
        }
        self.store(row, "accepted")
        return row

    def public(self, row):
        event = dict(row["snapshot"])
        stamp = event["last_observed_at"]
        if stamp and event["allocation"] != "released":
            if row.get("stale", False) or now() - datetime.fromisoformat(stamp) > FRESH_FOR:
                event["observation"] = "stale"
        return event

    def worker(self, once, interval):
        with (self.directory / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("a reservation worker is already active for this state directory")
            while True:
                for row in self.rows():
                    if row["snapshot"]["allocation"] != "released":
                        self.advance(row["snapshot"]["profile"], row["snapshot"]["reservation_id"])
                if once:
                    return
                time.sleep(interval)

    def advance(self, profile, reservation_id):
        with self.transaction():
            row = self.lookup(profile, reservation_id)
            if row["snapshot"]["allocation"] == "released":
                return
            dispatch = row["dispatch"] == "pending"
            if dispatch:
                row["dispatch"] = "claimed"
                self.store(row, "dispatch_claimed")
        slurm = Slurm(row["settings"], self.user)
        event = row["snapshot"]
        known = event["slurm"]["job_id"] if event["slurm"] else None
        if dispatch:
            try:
                known = slurm.submit(row["token"], row["job"])
            except LaunchRejected as exc:
                print(str(exc), file=sys.stderr)
                with self.transaction():
                    row = self.lookup(profile, reservation_id)
                    row["snapshot"].update(state="failed", allocation="released")
                    self.store(row, "dispatch_failed")
                return
            except SlurmUnavailable as exc:
                print(str(exc), file=sys.stderr)
            if known:
                with self.transaction():
                    row = self.lookup(profile, reservation_id)
                    self.record_job(row, known)
                    self.store(row, "scheduler_accepted")

        try:
            observed = slurm.observe(row["token"], known, row["created"])
        except SlurmUnavailable as exc:
            print(str(exc), file=sys.stderr)
            observed = None
        with self.transaction():
            # Reload after scheduler calls so a concurrent cancel cannot be overwritten.
            row = self.lookup(profile, reservation_id)
            if observed:
                self.record_observation(row, *observed)
            else:
                row["stale"] = True
                self.store(row, None)

        event = row["snapshot"]
        if event["cancel_requested"] and event["allocation"] != "released" and event["slurm"] and not row["cancel_sent"]:
            try:
                slurm.cancel(row["token"], event["slurm"]["job_id"])
            except SlurmUnavailable as exc:
                print(str(exc), file=sys.stderr)
                return
            with self.transaction():
                row = self.lookup(profile, reservation_id)
                row["cancel_sent"] = True
                self.store(row, "scheduler_cancel_requested")

    def record_job(self, row, job_id):
        row["dispatch"] = "bound"
        event = row["snapshot"]
        if event["slurm"] is None:
            event["slurm"] = {
                "cluster": row["settings"]["cluster"], "job_id": job_id,
                "state": None, "reason": None, "exit_code": None, "signal": None,
            }
            workspace = Path(row["job"]["work_dir"])
            event["logs"] = {kind: str(workspace / f"slurm-{job_id}.{ext}")
                             for kind, ext in (("stdout", "out"), ("stderr", "err"))}

    def record_observation(self, row, job_id, observed):
        event = row["snapshot"]
        previous = (event["state"], event["allocation"], event["slurm"])
        self.record_job(row, job_id)
        state, reason, exit_code, signal = observed
        raw = state_code(state)
        if raw in TERMINAL:
            event.update(state=TERMINAL[raw], allocation="released")
        elif raw in QUEUED:
            event.update(state="queued", allocation="unconfirmed")
        elif raw in RUNNING or raw in FINISHING:
            event.update(state="running" if raw in RUNNING else "finishing", allocation="held")
        event["slurm"] = {**event["slurm"], "state": state or None, "reason": reason,
                         "exit_code": exit_code, "signal": signal}
        event.update(observation="current", last_observed_at=now().isoformat())
        row["stale"] = False
        current = (event["state"], event["allocation"], event["slurm"])
        self.store(row, "scheduler_observed" if current != previous else None)
