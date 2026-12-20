"""Managed Java dTM with Docker or direct Linux workers."""
from concurrent.futures import Future, ThreadPoolExecutor
import fcntl
import json
import os
import platform as system_platform
from pathlib import Path
import re
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from .api import APIError, Route, equal, header
from .backends.docker import DockerWorker, LIMITS, WorkerError
from . import dtm_pause
from .dtm_campaign import campaign, interrupted_unit, schedule_retry
from .dtm_claims import HostClaims
from .dtm_containers import Fleet
from .dtm_hosts import ARCH, execution_backend, execution_arch
from .dtm_hardware import HardwareInventory
from .dtm_gpu import GpuScheduler
from .dtm_handover import handover, restore_group, shutdown
from .dtm_reservations import Reservations
from .worker_profiles import LinuxProfile, worker_for
from .dtm_pools import Inventory, MAX_SLOTS, bootstrap, check, credentials, host_authority, name, save
from .dtm_worker import ASSIGNMENT, GROUP, RECEIPT, classic_results, stage_group
from .ingest import BINARY_LIMIT
from .native_catalog import CAMPAIGN, retained_plan, NATIVE_OPTIONS
from .native_harness import latest
from .records import references, SHA256, identity
from .snapshots import read_regular
from .store import Store, canonical, sha256

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"completed", "incomplete", "cancelled", "unknown", "failed"}


def launch(work, task, binding, endpoint, timeout, *, recover=False):
    """Only the installed entry point receives the fixed Java assignment."""
    directory = work / "units" / task
    args = [sys.executable, "-B", str(ROOT / "dtm/bin/dtm_runUTM.py"),
            "-id=" + binding["identity"], "-w=" + str(work)]
    if recover:
        check(binding.get("offline_seconds") and json.loads(read_regular(directory / "allocation.json")) == binding,
              "Original allocation required for collection")
        args.append("--collect-only")
        target = endpoint.config if "process" in binding else endpoint.target
    else:
        save(directory / "allocation.json", binding)
        save(work / "TMmsgs" / ("dTMcmdline." + task), args)
        if endpoint.mailbox:
            target = endpoint.host.config if "process" in binding else endpoint.worker.target
    if recover or endpoint.mailbox:
        result = subprocess.run([*args, "--unit-mailbox"], input=canonical(target),
                                timeout=timeout, capture_output=True, cwd=directory)
    else:
        pipes = (endpoint.process.stdout.fileno(), endpoint.process.stdin.fileno())
        result = subprocess.run([*args, "--unit-pipes", *map(str, pipes)], pass_fds=pipes,
                                timeout=timeout, capture_output=True, cwd=directory)
    (directory / "dispatch.log").write_bytes(result.stdout + result.stderr)
    if not recover and endpoint.process and result.returncode in (0, 5) and endpoint.process.wait(timeout=10) != 0:
        return -1
    lines = result.stdout.splitlines()
    markers = [line for line in lines if line.startswith(b"%%RTN%% ")]
    if (not lines or not re.fullmatch(rb"PID [1-9][0-9]*", lines[0])
            or markers != [f"%%RTN%% {result.returncode}".encode()]):
        return -1
    if result.returncode in (0, 5):
        receipt = read_regular(directory / "receipt.json")
        save(directory / "returned.json", {"dispatch": result.returncode, "receipt": sha256(receipt),
                                           "allocation": binding})
    return result.returncode


def allocation(job, task):
    return {**task.get("endpoint", {}), "identity": task["identity"], "grant_generation": task["grant_generation"],
            "machine": task["machine"], "generation": task.get("generation", job["generation"]),
            "ticket": job["ticket"]}


def collect(store, work, job, tid):
    """Verify a private local worker journal and import all versions in one transaction."""
    task = job["tasks"][tid]
    directory = work / "units" / tid
    child = Store(directory / "state")
    _, history, _ = child.verified_history()
    records = [row for entry, _ in history for row in entry["records"]]
    returned = json.loads(read_regular(directory / "returned.json"))
    raw = read_regular(directory / "receipt.json")
    receipt = json.loads(raw)
    check(returned == {"dispatch": task["dispatch"], "allocation": allocation(job, task), "receipt": sha256(raw)}
          and returned["allocation"] == json.loads(read_regular(directory / "allocation.json"))
          and read_regular(work / "TMmsgs" / ("result." + tid)) == classic_results(receipt["attempts"]),
          "Conflicting dispatch evidence")
    expected = {"group": job["group"], "task": tid, "unit": task["unit"],
                "plan_id": task["plan_id"], "run_key": task["run_key"], "parent_plan_id": job["plan"]}
    check(latest(records, "annotation", [RECEIPT])["data"] == receipt
          and all(receipt[k] == v for k, v in expected.items()), "Mismatched worker receipt")
    parent = retained_plan(store, job["plan"])
    if "endpoint" in task:
        raw_transfer = read_regular(directory / "transfer.json")
        transfer = json.loads(raw_transfer)
        check(sha256(raw_transfer) == receipt["transfer_sha256"]
              and transfer["binding"] == sha256(canonical(allocation(job, task)))
              and transfer["input"] == parent["inputs_sha256"],
              "Mismatched transfer manifest")
        check([entry["attempt"] for entry in transfer["cases"]] ==
              [a["id"] for a in receipt["attempts"][:len(transfer["cases"])]]
              and all(a["status"] == "cancelled" for a in receipt["attempts"][len(transfer["cases"]):]),
              "Missing case evidence")
        for entry, attempt in zip(transfer["cases"], receipt["attempts"]):
            key = [CAMPAIGN, task["run_key"], attempt["test"], "original"]
            dispatch = latest(records, "attempt", key)["data"]["native_dispatch"]
            check(entry["host"] == task["machine"] and entry["recipe"] == dispatch["recipe_sha256"]
                  and dispatch["container_id"] == task["endpoint"].get("container")
                  and dispatch.get("process") == task["endpoint"].get("process")
                  and dispatch["engine"] == task["endpoint"]["engine"]
                  and dispatch["program_sha256"] == task["endpoint"]["program"], "Wrong worker or recipe")
            for filename, record in entry["files"].items():
                check(Path(filename).name == filename and SHA256.fullmatch(entry["attempt"]), "Invalid return path")
                data = read_regular(child.root / "native-work" / entry["attempt"] / "output" / filename,
                                    max(BINARY_LIMIT, record["size"]))
                check(sha256(data) == record["sha256"] and len(data) == record["size"], "Evidence transfer conflict")
    tests = [t for t in parent["tests"] if t["unit"] == task["unit"]]
    plan = retained_plan(child, task["plan_id"], records)
    check(plan == {**parent, "tests": tests, "units": [task["unit"]], "id": task["plan_id"]}
          and [a["test"] for a in receipt["attempts"]] == [t["id"] for t in tests],
          "Worker selection differs from parent plan")
    for attempt in receipt["attempts"]:
        key = [CAMPAIGN, task["run_key"], attempt["test"], "original"]
        saved = latest(records, "attempt", key)["data"]
        check(identity("attempt", key) == attempt["id"] and saved["status"] == attempt["status"]
              and saved["raw_tag"] == attempt["tag"], "Unverified attempt")
    # Only the controller can access the journals. Docker workers return framed bytes.
    rows = [row for row in records if row["kind"] != "annotation"]
    objects = {digest: child.read_object(digest, max_bytes=BINARY_LIMIT) for digest in references(rows)}
    store.commit("dtm-collect:" + task["run_key"], rows, objects)
    save(directory / "ack.json", {"receipt": sha256(canonical(receipt))})
    return receipt


def finalize(job):
    tasks = list(job["tasks"].values())
    items = [item for task in tasks for item in task.get("attempts", [])]
    complete = all(t["state"] == "completed" for t in tasks)
    job["state"] = "completed" if complete else "cancelled" if job["state"] == "cancelling" else "incomplete"
    job["totals"] = [len(items), sum(a["status"] == "passed" for a in items),
                     sum(a["status"] == "failed" for a in items)] if complete else None


def restore(store, root, job, *, deferred=()):
    """Reconcile confirmed returns after a controller interruption. Never infer a start."""
    work = root / job["ticket"]
    for tid, task in job["tasks"].items():
        if task["state"] != "running" or tid in deferred:
            continue
        try:
            returned = json.loads(read_regular(work / "units" / tid / "returned.json"))
            check(returned["dispatch"] in (0, 5), "Unconfirmed return")
            task["dispatch"] = returned["dispatch"]
            receipt = collect(store, work, job, tid)
            task.update(state=receipt["state"], attempts=receipt["attempts"], run_id=receipt["run_id"])
            task.pop("error", None)
            task.pop("retryable", None)
            if "transfer_sha256" in receipt:
                task["transfer_sha256"] = receipt["transfer_sha256"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if any(task["state"] in ("queued", "running") for task in job["tasks"].values()):
        job["state"] = "unknown"
    else:
        finalize(job)


class Managed:
    def __init__(self, root, store):
        self.root, self.store = root, store
        credential_file = root / "config.json"
        for path in (root, credential_file):
            check(not path.is_symlink() and path.stat().st_uid == os.getuid()
                  and not path.stat().st_mode & 0o077, "Use a private pool directory and credentials")
        self.config = json.loads(credential_file.read_bytes())
        self.users = credentials(self.config)
        local = {a: p for p, a in ARCH.items()}.get(system_platform.machine(), "linux/arm64")
        platform = self.config.get("platform", local)
        self.direct = execution_backend(self.config, sys.platform) == "linux"
        self.offline = self.config.get("offline_seconds", 0)
        check(type(self.offline) is int and 0 <= self.offline <= 3600,
              "Use a 0–3600 second offline window")
        self.cpu_plans = []
        if self.direct:
            from .dtm_linux import LinuxFleet
            check(self.config.get("linux_hosts"), "Configure trusted Linux worker hosts")
            self.approved = self.config.get("approved_plans")
            check(isinstance(self.approved, list) and all(isinstance(v, str) and SHA256.fullmatch(v)
                                                         for v in self.approved), "List trusted Linux plan IDs")
            tools = self.config.get("linux_toolchains", {platform: self.config.get("linux_toolchain")})
            check(isinstance(tools, dict) and tools, "Specify a toolchain fingerprint per Linux architecture")
            self.profiles = {p: LinuxProfile(t, p, LIMITS) for p, t in tools.items()}
            records = self.store.records()
            for identifier in self.approved:
                try:
                    plan = retained_plan(self.store, identifier, records)
                    if "linux_toolchain" in plan:
                        worker = worker_for(plan)
                        self.cpu_plans.append({"id": identifier, "compiler": worker.compiler,
                                               "toolchain": worker.toolchain, "platform": worker.platform,
                                               "units": plan["units"], "test_count": len(plan["tests"])})
                except (ValueError, KeyError, TypeError):
                    continue
            self.worker = None
        else:
            check(self.config.get("worker_image") and self.config.get("scheduler_image"),
                  "Configure pinned worker and scheduler images for Docker")
            self.worker = DockerWorker(self.config.get("worker_image"), platform=platform)
            self.profiles = {platform: self.worker}
            scheduler = DockerWorker(self.config.get("scheduler_image"), platform=platform)
            scheduler.verify_runtime()
        profiles = bootstrap((root / "site.xml").read_bytes(), {ARCH[p] for p in self.profiles})["profiles"]
        shared = {}
        self.authority = host_authority(self.config, profiles, shared=shared)
        self.owner = (root / "controller.lock").open("a")
        fcntl.flock(self.owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = root / "binding.json"
        expected = {"store": sha256(str(store.root.resolve()).encode()), "worker": None if self.direct else self.worker.image}
        if self.direct:
            expected.update(linux_hosts=sha256(canonical(self.config["linux_hosts"])), toolchains=tools)
        elif self.config.get("ssh_hosts"):
            expected["ssh_hosts"] = sha256(canonical(self.config["ssh_hosts"]))
        self.claims = HostClaims(root, shared, self.config, self.direct) if shared else None
        if self.claims:
            expected["shared"] = {"directory": str(self.claims.directory.resolve()), "profiles": shared}
        if binding.exists():
            check(json.loads(binding.read_bytes()) == expected, "Pool spool belongs to another store or worker image")
        else:
            save(binding, expected)
        self.generation = uuid4().hex
        self.lock, self.stop = Lock(), Event()
        self.jobs, self.executions, self.cleanup_after = {}, {}, {}
        self.recoveries = {}
        self.recheck = {}
        self.journal = root / "jobs.json"
        if self.journal.exists():
            self.jobs = json.loads(self.journal.read_bytes())
            for job in self.jobs.values():
                if job["state"] not in TERMINAL or job["state"] == "unknown":
                    if job.get("resume_unstarted") and job["state"] in ("queued", "running"):
                        job["resume_pending"] = True
                    if job["state"] == "cancelling":
                        job["cancel_requested"] = True
                    if job.get("gpu_job"):
                        task = job["tasks"]["1"]
                        if task["state"] == "running" or task.get("gpu_result"):
                            job["state"] = "unknown"
                        else:
                            job.pop("gpu", None)
                            recovering_frontend = (job.get("frontend", {}).get("state") == "running"
                                                   and job.get("cancel_requested"))
                            state = "cancelling" if recovering_frontend else "cancelled" if job.get("cancel_requested") else "queued"
                            job.update(group=None, state=state, generation=self.generation)
                            job["tasks"] = {"1": {"unit": task["unit"],
                                                 "state": "cancelled" if job["state"] == "cancelled" else "queued"}}
                    elif any(t["state"] == "running" and t.get("endpoint", {}).get("offline_seconds")
                             for t in job["tasks"].values()):
                        job["state"] = "unknown"
                    else:
                        restore(store, root, job)
                        schedule_retry(job)
            save(self.journal, self.jobs)
        self.error = None
        # One parked collector per profile may coexist with active workers.
        self.pool = ThreadPoolExecutor(max_workers=MAX_SLOTS + len(profiles))
        self.fleet = (LinuxFleet(self.profiles, self.generation, self.config) if self.direct
                      else Fleet(self.worker, self.generation, self.config))
        if self.offline:
            self.fleet.hosts.mailbox = True
        self.classes = None
        with (root / "scheduler.log").open("ab") as log:
            if self.direct:
                self.classes = TemporaryDirectory(prefix="scheduler-", dir=root)
                sources = sorted((ROOT / "dtm/src").glob("*.java"))
                subprocess.run(["javac", "-proc:none", "-d", self.classes.name, *sources], stdout=log,
                               stderr=log, timeout=90, check=True)
                command = ["java", "-cp", self.classes.name, "ManagedPool"]
            else:
                command = ["docker", "run", "--rm", "-i", "--pull=never", "--network", "none",
                           "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                           "--entrypoint", "java", scheduler.image, "-cp", "/opt/opencti-dtm/classes", "ManagedPool"]
        self.java_command = command
        self.java = self.start_java()
        self.epoch = self.generation
        self.last_handover = None
        try:
            check(self.command("VERSION") == "MANAGED%6", "Rebuild the managed scheduler")
            if self.claims:
                check(self.command("DRAINED") == "DRAINED", "Rebuild scheduler for shared hosts")
            # Group IDs survive controller restarts for queued assignments.
            high = max((int(j["group"]) for j in self.jobs.values() if j.get("group")), default=1)
            self.command("COUNTER", high)
            self.inventory = Inventory(root, self.command, self.fleet, self.users, {ARCH[p] for p in self.profiles},
                                       self.config.get("capacity_percent", 80), claims=self.claims)
            self.hardware = HardwareInventory(self.config, self.inventory.state["profiles"], self.direct)
            self.gpu = GpuScheduler(self)
            self.reservations = Reservations(self)
            for job in self.jobs.values():
                if job["state"] == "unknown":
                    if not job.get("gpu_job"):
                        self.reconcile(job)
                    elif job["tasks"]["1"].get("gpu_result"):
                        self.gpu.finish(job)
            self.probe(initial=True)
            self.thread = Thread(target=self.pump, daemon=True)
            self.thread.start()
        except Exception:
            self.close()
            raise

    def start_java(self):
        with (self.root / "scheduler.log").open("ab") as log:
            return subprocess.Popen(self.java_command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)

    def command(self, *fields):
        parts = [str(field) for field in fields]
        check(all(re.fullmatch(r"[^%\r\n|]+", part) for part in parts), "Invalid dTM field")
        self.java.stdin.write(("%".join(parts) + "\n").encode())
        self.java.stdin.flush()
        if not select.select([self.java.stdout], [], [], 15)[0]:
            self.error = "Scheduler response timeout"
            raise OSError(self.error)
        reply = self.java.stdout.readline().decode().strip()
        check(reply and not reply.startswith("FAIL%"), reply or "Java scheduler disconnected", 503)
        return reply

    def probe(self, initial=False):
        inv = self.inventory
        inv.sample = int(time.time())
        if not initial:
            self.fleet.hosts.probe(inv.state)
            inv.apply()
        inv.healthy_until = inv.sample + 30
        if any(job["state"] == "unknown" for job in self.jobs.values()):
            inv.healthy_until = 0
        self.command("HEALTH", inv.healthy_until)

    @staticmethod
    def unstarted(work, job, tid):
        """Require the original staged assignment with no trace of dispatch."""
        task = job["tasks"][tid]
        unit = work / "units" / tid
        try:
            manifest = json.loads(read_regular(work / "dtm-group.json"))
            entry = {k: task[k] for k in ("unit", "plan_id", "run_key")}
            expected = dict(entry, group=job["group"], task=tid, parent_plan_id=job["plan"])
            if (task["state"] != "queued" or set(task) - {*entry, "identity", "state", "error"}
                    or task["identity"] != f"{job['group']}:{tid}:{task['unit']}"
                    or manifest["schema"] != GROUP or manifest["group"] != job["group"]
                    or manifest["parent_plan_id"] != job["plan"] or manifest["tasks"][tid] != entry
                    or any(path.is_symlink() for path in (unit.parent, unit, unit / "state"))
                    or {p.name for p in unit.iterdir()} != {"state"}
                    or any((work / "TMmsgs" / (prefix + tid)).exists()
                           for prefix in ("dTMcmdline.", "result."))
                    or (not job.get("cancel_requested") and (work / "TMmsgs" / f"dtm_cancel.{tid}").exists())):
                return False
            records = Store(unit / "state").records()
            return (latest(records, "annotation", [ASSIGNMENT])["data"] == expected
                    and not any(record["kind"] == "run" for record in records))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def verified_loss(self, job, tid, task):
        """Use the original generation even if a queued sibling has been restored."""
        if (not job.get("retry_lost") or job.get("attempt", 1) >= 3 or job.get("retry_key")
                or job.get("retry_error") or task["state"] != "failed"
                or not task.get("retryable") or not task.get("worker_lost")):
            return False
        directory = self.root / job["ticket"] / "units" / tid
        return interrupted_unit(directory, allocation(job, task), task)

    def resume_queue(self, job, queued):
        """Restore only undispatched tasks, retaining original unit identities."""
        try:
            check(job.get("resume_unstarted") and job.get("resume_pending")
                  and job["owner"] in self.users and not job.get("cancel_requested")
                  and all(t["state"] in ("completed", "queued") or self.verified_loss(job, tid, t)
                          for tid, t in job["tasks"].items()),
                  "Assignment needs manual recovery", 409)
            policy = self.inventory.state["policies"][job["owner"]]
            self.check_selection(job["pool"], policy)
            _, worker, target, placement = self.cpu_placement(job["plan"], job["pool"])
            check(target == job["arch"] and worker.limits["cpus"] == job["minimum_cpus"],
                  "Original worker requirements changed", 409)
        except (ValueError, KeyError, OSError):
            for task in queued:
                task.update(state="failed", retryable=True, error="Queue restoration refused. Review plan and policy.")
            job.pop("resume_pending")
            finalize(job)
            return
        for task in job["tasks"].values():
            if task["state"] in ("completed", "failed"):
                task.setdefault("generation", job["generation"])
        if job["priority"] > policy["max_priority"]:
            job.setdefault("submitted_priority", job["priority"])
            job["priority"] = policy["max_priority"]
        job["placement"] = placement
        restore_group(self, job)
        job.update(state="queued", generation=self.generation, queue_restores=job.get("queue_restores", 0) + 1)
        job.pop("resume_pending")

    def reconcile(self, job):
        """Reconcile evidence before considering explicitly opted-in queued work."""
        if job.get("gpu_job"):
            check(job["state"] == "unknown", "GPU attempt is not interrupted", 409)
            # An interrupted GPU allocation is reconciled by its original reservation ID.
            return job
        check(job["state"] in ("unknown", "incomplete"), "Job is not interrupted", 409)
        check(job["generation"] != self.generation or job["state"] != "unknown",
              "Restart the scheduler before reconciling an uncertain group", 409)
        work = self.root / job["ticket"]
        deferred = set()
        for tid, task in job["tasks"].items():
            directory = work / "units" / tid
            if task["state"] == "queued":
                # A START is journaled before any launch. Never requeue a
                # contradictory record, even if the journal still says queued.
                if not self.unstarted(work, job, tid):
                    task["error"] = "Unverified queued assignment. Inspect the retained spool."
                elif job.get("cancel_requested"):
                    task.update(state="cancelled")
                elif not job.get("resume_pending"):
                    task.update(state="failed", retryable=True, error="Queue interrupted before dispatch")
                else:
                    task.pop("error", None)
            elif task["state"] == "running" or (task["state"] == "failed" and
                                                  (directory / "returned.json").exists()):
                key = (job["ticket"], tid)
                endpoint = task.get("endpoint", {})
                offline = endpoint.get("offline_seconds")
                if offline:
                    deferred.add(tid)
                try:
                    with (directory / "dispatch.lock").open("a") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        engine = self.fleet.hosts.engine(task["machine"])
                        if self.direct:
                            check(engine.expected["host_id"] == endpoint["engine"], "Reconnect the original Linux host")
                            live = not engine.stopped(endpoint["owner"])
                        else:
                            check(engine.engine_id() == endpoint["engine"], "Reconnect the original engine")
                            check(engine.image == endpoint.get("worker_image", endpoint["image"]), "Reconnect the original worker image")
                            found = engine.inspect("opencti-dtm-unit-" + endpoint["owner"], endpoint["owner"],
                                                   task.get("generation", job["generation"]), endpoint["container"])
                            live = found and found.state not in ("dead", "exited")
                        returned = (directory / "returned.json").exists()
                        if offline and not returned and (live or (directory / "receipt.json").exists()):
                            # Re-read only. No START, no unit payload, no new worker.
                            if key not in self.recoveries:
                                self.recoveries[key] = self.pool.submit(
                                    launch, work, tid, allocation(job, task), engine, offline + 60, recover=True)
                            continue
                        if live:
                            if not offline or not returned:
                                continue
                            # Confirm the original journal before releasing retained remote output.
                            task["dispatch"] = json.loads(read_regular(directory / "returned.json"))["dispatch"]
                            check(task["dispatch"] in (0, 5), "Unverified return")
                            collect(self.store, work, job, tid)
                            if self.direct:
                                from .dtm_linux import release
                                release(engine, endpoint["owner"])
                            else:
                                engine.cli("rm", "--force", found.id, missing=True)
                        deferred.discard(tid)
                        if returned:
                            task.update(state="running", worker_released=True)
                        else:
                            task.update(state="failed", retryable=True, error="Confirmed worker loss")
                            if job.get("retry_lost") and interrupted_unit(directory, allocation(job, task), task):
                                task["worker_lost"] = True
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    # A stopped container on a different engine proves nothing.
                    continue
        restore(self.store, self.root, job, deferred=deferred)
        tasks = list(job["tasks"].values())
        if job.get("resume_pending") and not any(t["state"] == "running" for t in tasks):
            queued = [t for t in tasks if t["state"] == "queued"]
            if not queued:
                job.pop("resume_pending")
            elif not any(t.get("error") for t in queued):
                self.resume_queue(job, queued)
        if deferred:
            self.recheck[job["run_key"]] = time.monotonic() + 3
        else:
            self.recheck.pop(job["run_key"], None)
        if job.get("cancel_requested") and job["state"] != "unknown":
            job["state"] = "cancelled"
        schedule_retry(job)
        save(self.journal, self.jobs)
        return job

    def retry(self, job, body, *, automatic=False):
        check(set(body) == {"run_key"}, "Provide a new retry run key")
        check(job["state"] == "incomplete" and not job.get("cancel_requested"), "Job cannot be retried", 409)
        units = {t["unit"] for t in job["tasks"].values() if t.get("retryable") and t["state"] == "failed"}
        check(units and job.get("attempt", 1) < 3, "No confirmed lost units or retry limit reached", 409)
        previous = next((j for j in self.jobs.values() if j.get("retry_of") == job["run_key"]), None)
        if previous:
            check(previous["run_key"] == body["run_key"], "This job already has a retry", 409)
            return previous
        check(isinstance(body["run_key"], str) and body["run_key"] not in self.jobs, "Choose a fresh retry key", 409)
        check(job["owner"] in self.users, "Submission owner no longer configured", 403)
        ceiling = self.inventory.state["policies"][job["owner"]]["max_priority"]
        submission = {"plan": job["plan"], "pool": job["pool"], "run_key": body["run_key"],
                      "priority": min(job["priority"], ceiling)}
        if automatic:
            submission.update(retry_lost=True, resume_unstarted=job.get("resume_unstarted", False))
        return self.submit(submission, job["owner"], parent=job, units=units)

    def automatic_retry(self, job):
        """Recheck all admission permissions and evidence at the time of retry."""
        schedule_retry(job)
        if not job.get("retry_pending"):
            save(self.journal, self.jobs)
            return
        try:
            for tid, task in job["tasks"].items():
                if task["state"] == "completed":
                    continue
                check(self.verified_loss(job, tid, task),
                      "Review the interrupted assignment before retry", 409)
            self.retry(job, {"run_key": "retry-" + uuid4().hex}, automatic=True)
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            # Never create a second child after an uncertain group close.
            if job.get("retry_key") or self.error:
                raise
            job.pop("retry_pending", None)
            job["retry_error"] = str(exc) if isinstance(exc, APIError) else "Check the original plan and worker configuration"
            save(self.journal, self.jobs)

    def confirmed_loss(self, job, tid):
        """Look before cleanup. Removing a live endpoint cannot prove it was lost."""
        task = job["tasks"][tid]
        endpoint = task.get("endpoint")
        if not job.get("retry_lost") or job.get("cancel_requested") or not endpoint:
            return False
        try:
            engine = self.fleet.hosts.engine(task["machine"])
            if self.direct:
                stopped = engine.expected["host_id"] == endpoint["engine"] and engine.stopped(endpoint["owner"])
            else:
                if (engine.engine_id() != endpoint["engine"]
                        or engine.image != endpoint.get("worker_image", endpoint["image"])):
                    return False
                found = engine.inspect("opencti-dtm-unit-" + endpoint["owner"], endpoint["owner"],
                                       job["generation"], endpoint["container"])
                stopped = found is None or found.state in ("dead", "exited")
            return stopped and interrupted_unit(self.root / job["ticket"] / "units" / tid, allocation(job, task), task)
        except (ValueError, OSError, KeyError, subprocess.SubprocessError):
            return False

    def check_selection(self, selection, policy):
        check(isinstance(selection, str) and len(selection.split("/")) <= 2
              and all(name(p) in self.inventory.state["pools"] for p in selection.split("/")), "Unknown pool")
        check(not policy["pools"] or set(selection.split("/")) <= set(policy["pools"]),
              "Pool outside user policy", 403)

    def cpu_placement(self, plan_id, selection):
        if self.direct:
            check(plan_id in self.approved, "Direct execution requires an operator-approved plan", 403)
        plan = retained_plan(self.store, plan_id)
        profile = self.profiles.get(plan.get("platform"))
        check(profile and (self.direct or plan.get("linux_toolchain") is None),
              "No configured worker for this platform and toolchain", 409)
        check(plan.get("options_reader") == NATIVE_OPTIONS and plan["image_id"] == profile.image
              and all(t.get("driver", "regression") in {"regression", "application", "script"} for t in plan["tests"]),
              "Choose a native plan compatible with this worker backend")
        target = execution_arch(plan)
        worker = worker_for(plan)
        state = self.inventory.state
        placement = selection
        if self.direct:
            check(isinstance(worker, LinuxProfile), "Use an approved native Linux compiler plan", 409)
            drivers = {"application", "script"} if plan.get("linux_wrapper") else {"regression"}
            check(all(t.get("driver", "regression") in drivers for t in plan["tests"]),
                  "Use an approved direct Linux driver", 409)
            compatible = [h for h in state["profiles"] if state["architectures"][h] == target
                          and self.fleet.hosts.engine(h).matches(worker)]
            check(any(h in state["pools"][pool] for pool in selection.split("/") for h in compatible),
                  "No compatible registered compiler in the requested pools", 409)
            # Keep eligible configured profiles in the selection so Java can
            # reevaluate membership changes without admitting the wrong compiler.
            placement = "/".join(pool + ":" + ",".join(compatible) for pool in selection.split("/"))
        check(any(state["architectures"][h] == target for pool in selection.split("/") for h in state["pools"][pool]),
              f"No {target} worker in the requested pools", 409)
        return plan, worker, target, placement

    def submit(self, body, actor, *, parent=None, units=None):
        check({"plan", "run_key"} <= set(body) <= {"pool", "plan", "run_key", "priority", "resume_unstarted", "retry_lost"}
              and all(type(body.get(flag, False)) is bool for flag in ("resume_unstarted", "retry_lost")),
              "Supply plan, run_key and optional pool, priority, resume_unstarted and retry_lost")
        policy = self.inventory.state["policies"][actor]
        key, plan_id = body["run_key"], body["plan"]
        check(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key)
              and isinstance(plan_id, str) and SHA256.fullmatch(plan_id), "Invalid run key or plan ID")
        if key in self.jobs:
            job = self.jobs[key]
            original = {**job, "priority": job.get("submitted_priority", job["priority"])}
            check(not job.get("retry_of") and all(original.get(k) == v for k, v in {**body, "owner": actor}.items()),
                  "Run key conflict", 409)
            return job
        body = {"pool": policy["default_pool"], **body}
        selection = body["pool"]
        self.check_selection(selection, policy)
        priority = body.get("priority", policy["priority"])
        check(type(priority) is int and 0 <= priority <= policy["max_priority"], "Priority exceeds user policy", 403)
        check(self.inventory.applied == self.inventory.state["revision"], "Inventory acknowledgement pending", 409)
        check(self.inventory.healthy_until > time.time(), "No fresh runtime probe", 409)
        if plan_id in self.gpu.plans:
            check(not (body.get("resume_unstarted") or body.get("retry_lost")), "GPU jobs use device reservation recovery")
            check(not parent and not units, "Submit a fresh GPU run key")
            return self.gpu.submit(body, actor, priority)
        plan, worker, target, placement = self.cpu_placement(plan_id, selection)
        ticket = uuid4().hex
        work = self.root / ticket
        reply = self.command("OPENGRP", actor, priority, placement, "Linux", target, "null", 0,
                             "scheduler.log", "native", "None", ticket, ticket, worker.limits["cpus"])
        group = reply.split("%")[1]
        try:
            tasks = stage_group(self.store, plan_id, group, work, selected_units=units)["tasks"]
            for tid, task in tasks.items():
                ident = f"{group}:{tid}:" + task["unit"]
                check(self.command("RUN", ticket, tid, task["unit"]) == "ACCEPT%" + ident, "Invalid Java task")
                task.update(identity=ident, state="queued")
        except Exception:
            self.command("DROP", ticket)
            raise
        job = self.jobs[key] = {**body, "arch": target, "owner": actor, "group": group, "priority": priority, "generation": self.generation,
                                "ticket": ticket, "tasks": tasks, "state": "unknown",
                                "placement": placement, "minimum_cpus": worker.limits["cpus"],
                                "drivers": sorted({t.get("driver", "regression") for t in plan["tests"]}),
                                "requirements": {"device_type": "cpu", "cpu_slots": 1, "platform": plan["platform"]}}
        if self.direct:
            job["requirements"].update(compiler=worker.compiler, linux_toolchain=worker.toolchain)
        if parent:
            job.update(retry_of=parent["run_key"], attempt=parent.get("attempt", 1) + 1)
            parent["retry_key"] = key
            parent.pop("retry_pending", None)
            parent.pop("retry_error", None)
        save(self.journal, self.jobs)
        check(self.command("CLSGRP", ticket) == "GRPQUEUED%" + group, "Uncertain group close", 503)
        job["state"] = "queued"
        save(self.journal, self.jobs)
        return job

    def cancel(self, job):
        if not job.get("gpu_job") and job["state"] in ("completed", "incomplete"):
            self.reservations.cancel_retained(job)
        if job.get("retry_key") and job.get("retry_lost"):
            child = self.jobs[job["retry_key"]]
            if child.get("retry_lost"):
                self.cancel(child)
                return job
        if job.pop("retry_pending", False):
            job.update(state="cancelled", cancel_requested=True)
            save(self.journal, self.jobs)
            return job
        if job["state"] == "unknown" and (job.get("resume_pending") or job.get("retry_lost")):
            # Withdraw the queued siblings without declaring the detached
            # worker stopped. Its original evidence still needs reconciliation.
            job.pop("resume_pending", None)
            job["cancel_requested"] = True
            save(self.journal, self.jobs)
            return job
        if job.get("gpu_job"):
            if job["state"] == "unknown" or job["state"] not in TERMINAL:
                job["cancel_requested"] = True
                if job["state"] == "unknown":
                    pass  # Recovery continues to poll the original remote attempt.
                elif job["group"] is None and job.get("frontend", {}).get("state") == "running":
                    job["state"] = "cancelling"
                    (self.root / job["ticket"] / "frontend.cancel").touch()
                elif job["group"] is None:
                    job["state"] = "cancelled"
                    job.pop("queue_reason", None)
                    if job.get("frontend", {}).get("state") == "queued":
                        job["frontend"]["state"] = "cancelled"
                    job["tasks"]["1"]["state"] = "cancelled"
                else:
                    job["state"] = "cancelling"
                    save(self.journal, self.jobs)
                    self.command("KILL", job["ticket"])
                save(self.journal, self.jobs)
            return job
        if job["state"] not in TERMINAL:
            for tid in job["tasks"]:
                (self.root / job["ticket"] / "TMmsgs" / ("dtm_cancel." + tid)).touch()
            job.update(state="cancelling", cancel_requested=True)
            save(self.journal, self.jobs)
            self.command("KILL", job["ticket"])
            for tid, task in job["tasks"].items():
                # A parked collector observes the durable cancel marker before
                # its next send. No executable is running, and an extra remote
                # cancel can race the idle worker's normal exit.
                if dtm_pause.parked(task):
                    continue
                endpoint = self.fleet.active.get((job["ticket"], tid))
                if endpoint and not self.offline:
                    endpoint.cancel()
                elif endpoint:
                    # The transfer process also observes the durable marker on reconnect.
                    try:
                        endpoint.cancel()
                    except WorkerError as exc:
                        if exc.code not in ("docker_disconnected", "linux_disconnected"):
                            raise

        return job

    def tick(self):
        for key, future in list(self.recoveries.items()):
            if future.done():
                del self.recoveries[key]
        for run_key, after in list(self.recheck.items()):
            if time.monotonic() >= after:
                job = self.jobs[run_key]
                self.reconcile(job)
                if job["state"] != "unknown":
                    self.probe()
        if self.claims:
            self.claims.tick(self)
        self.reservations.tick()
        if time.time() - self.inventory.sample > 10:
            self.probe()
        for job in self.jobs.values():
            if job.get("gpu_job") and job["state"] == "unknown":
                self.gpu.advance(job)
            elif job.get("frontend") and job["state"] == "cancelling" and job["group"] is None:
                self.gpu.prepare_frontend(job)
        if self.inventory.healthy_until > time.time():
            for job in list(self.jobs.values()):
                if job.get("retry_pending"):
                    self.automatic_retry(job)
            for job in sorted(self.jobs.values(), key=lambda j: -j.get("priority", 0)):
                if job.get("gpu_job") and job["state"] == "queued" and job["group"] is None:
                    self.gpu.admit(job)
        active = {j["ticket"]: j for j in self.jobs.values()
                  if j["state"] not in TERMINAL and (not j.get("gpu_job") or j["group"] is not None)}
        if not active:
            self.fleet.trim(self.inventory.state)
            return
        events = self.command("POLL").partition("%")[2]
        for event in events.split("|") if events else ():
            action, ticket, ident, value = event.split("%")
            job = active[ticket]
            tid = ident.split(":", 2)[1]
            task = job["tasks"][tid]
            check(task["identity"] == ident, "Java assignment mismatch")
            work = self.root / ticket
            if action == "START":
                value, grant = value.split(":")
                check(task["state"] == "queued" and value in self.inventory.state["profiles"], "Unexpected allocation")
                check(self.inventory.state["architectures"][value] == job["arch"], "Wrong assignment architecture")
                task["grant_generation"] = int(grant)
                task.update(machine=value, state="running", started=time.time())
                if job["state"] != "cancelling":
                    job["state"] = "running"
                if job.get("gpu_job"):
                    check(value == job["gpu"]["machine"], "GPU allocation on wrong worker")
                    job.pop("queue_reason", None)
                    save(self.journal, self.jobs)
                    continue
                plan = retained_plan(self.store, job["plan"])
                worker = worker_for(plan)
                try:
                    endpoint = self.fleet.bind((ticket, tid), value, worker)
                except (ValueError, OSError, subprocess.SubprocessError):
                    task["error"] = "Assigned worker unavailable"
                    failure = Future()
                    failure.set_result(-1)
                    self.executions[ticket, tid] = failure
                    continue
                identity = ({"process": endpoint.id, "linux_toolchain": worker.toolchain, "compiler": worker.compiler} if self.direct
                            else {"container": endpoint.id})
                task["endpoint"] = {**identity, "worker_pid": endpoint.pid,
                                    "engine": endpoint.engine, "image": worker.image, "platform": worker.platform,
                                    "owner": endpoint.owner, "mailbox": endpoint.mailbox,
                                    "program": endpoint.program, "endpoint_sha256": endpoint.endpoint}
                if self.offline:
                    task["endpoint"]["offline_seconds"] = self.offline
                if not self.direct and endpoint.worker.image != worker.image:
                    task["endpoint"]["worker_image"] = endpoint.worker.image
                count = task["case_count"] = sum(t["unit"] == task["unit"] for t in plan["tests"])
                save(self.journal, self.jobs)
                binding = allocation(job, task)
                timeout = 30 + self.offline + count * (worker.limits["timeout_seconds"] + 10)
                if count > 1 and not self.offline:
                    timeout += dtm_pause.PAUSE_SECONDS
                self.executions[ticket, tid] = self.pool.submit(launch, work, tid, binding, endpoint, timeout)
            else:
                if job.get("gpu_job"):
                    check(task.get("gpu_result"), "GPU completion without verified evidence")
                    task["state"] = "returned"
                    save(self.journal, self.jobs)
                    continue
                dtm_pause.finish(work / "units" / tid, task, job.get("cancel_requested"))
                task.pop("pending_finish", None)
                task.update(state="failed", finished=time.time(), dispatch=int(value))
                try:
                    if value in ("0", "5"):
                        receipt = collect(self.store, work, job, tid)
                        task.update(state=receipt["state"], attempts=receipt["attempts"], run_id=receipt["run_id"],
                                    transfer_sha256=receipt["transfer_sha256"])
                    elif not job.get("cancel_requested"):
                        task.update(retryable=True, error="Dispatch failed. Worker stop confirmed.")
                except (OSError, ValueError, KeyError, TypeError):
                    task["error"] = "Evidence verification failed. Retained the worker store."
                save(self.journal, self.jobs)
        for (ticket, tid), result in list(self.executions.items()):
            if not result.done():
                dtm_pause.advance(self, active[ticket], tid)
            elif self.cleanup_after.get((ticket, tid), 0) <= time.monotonic():
                task = active[ticket]["tasks"][tid]
                code = -1 if result.exception() else result.result()
                if code not in (0, 5) and (ticket, tid) not in self.cleanup_after:
                    if self.confirmed_loss(active[ticket], tid):
                        task["worker_lost"] = True
                try:
                    self.fleet.release((ticket, tid))
                except (OSError, ValueError, subprocess.SubprocessError):
                    # Keep the Java reservation until the original engine confirms cleanup.
                    task["error"] = "Waiting for worker stop confirmation"
                    self.cleanup_after[ticket, tid] = time.monotonic() + 5
                    continue
                self.cleanup_after.pop((ticket, tid), None)
                task.pop("error", None)
                self.inventory.apply()
                task.update(pending_finish=code, worker_released=True)
                self.command("COMPLETE", ticket, task["identity"], code)
                del self.executions[ticket, tid]
        for ticket, job in active.items():
            if job.get("gpu_job"):
                task = job["tasks"]["1"]
                if task["state"] == "running":
                    if not task.get("gpu_result"):
                        self.gpu.advance(job)
                    continue
                if task["state"] == "queued" and job["state"] != "cancelling":
                    continue
                if self.command("DROP", ticket) != "OK":
                    continue
                if task.get("gpu_result"):
                    self.gpu.finish(job)
                else:
                    task["state"] = job["state"] = "cancelled"
                    job.pop("queue_reason", None)
                    save(self.journal, self.jobs)
                continue
            tasks = list(job["tasks"].values())
            if any(t["state"] == "running" for t in tasks):
                continue
            if job["state"] != "cancelling" and any(t["state"] == "queued" for t in tasks):
                continue
            if self.command("DROP", ticket) != "OK":
                continue
            for task in tasks:
                if task["state"] == "queued":
                    task["state"] = "cancelled"
            finalize(job)
            schedule_retry(job)
            save(self.journal, self.jobs)

    def pump(self):
        while not self.stop.wait(.1):
            with self.lock:
                try:
                    self.tick()
                except Exception as error:
                    self.error = type(error).__name__
                    self.inventory.healthy_until = 0
                    return

    def close(self):
        self.stop.set()
        if hasattr(self, "thread"):
            self.thread.join()
        # No further re-admission is possible once the controller stops.
        for job in self.jobs.values():
            for tid, task in job["tasks"].items():
                if (job["ticket"], tid) in self.executions and task.get("pause", {}).get("state") in dtm_pause.PENDING:
                    (self.root / job["ticket"] / "TMmsgs" / ("dtm_cancel." + tid)).touch()
        shutdown(self.java)
        self.pool.shutdown(wait=True)
        if hasattr(self, "hardware"):
            self.hardware.close()
        self.fleet.close()
        if self.classes:
            self.classes.cleanup()
        self.owner.close()

    def resolve(self, path, headers, policy):
        if not path.startswith("/v1/dtm/"):
            return None
        route = path[len("/v1/dtm/"):]
        browser = header(headers, "Origin") is not None or any(k.lower().startswith("sec-fetch-") for k in headers)
        if browser:
            check(header(headers, "Sec-Fetch-Site") in (None, "same-origin")
                  and equal(header(headers, "Authorization"), "Bearer " + policy.browser_token)
                  and equal(header(headers, "X-CTI-Intent"), policy.browser_intent), "Invalid browser request", 403)
            token = header(headers, "X-DTM-Token")
        else:
            authorization = header(headers, "Authorization") or ""
            token = authorization[7:] if authorization.startswith("Bearer ") else None
        actor = next((a for a, (_, secret) in self.users.items() if equal(token, secret)), None)
        check(actor, "Enter a pool credential", 401)
        role = self.users[actor][0]

        def call(body=None):
            with self.lock:
                try:
                    check(not self.error and self.java.poll() is None, "Scheduler unavailable. Inspect the spool.", 503)
                    return json.loads(canonical(self.request(route, actor, role, body)))
                except APIError:
                    raise
                except (KeyError, TypeError, ValueError) as exc:
                    raise APIError(400, "dtm_invalid", "Invalid pool request or unavailable plan") from exc
                except (OSError, subprocess.SubprocessError) as exc:
                    raise APIError(503, "dtm_unavailable", "Check the scheduler and private spool") from exc

        def authorize(headers):
            if browser:
                policy.authorize(headers)
            if route.split("/")[0] not in {"jobs", "reservations"}:
                check(role == "admin", "Administrator credential required", 403)

        return Route(read=call, write=call, authorize=authorize, json_body=True)

    def request(self, route, actor, role, body):
        if route == "scheduler/handover" and body is not None:
            check(role == "admin", "Administrator credential required", 403)
            return handover(self, actor, body)
        if route == "reservations" and body is None:
            return self.reservations.visible(actor, role == "admin")
        if (route == "reservations" or route.startswith("reservations/")) and body is not None:
            return self.reservations.change(route, body, actor, role == "admin")
        if route == "gpu-pipelines" and body is not None:
            check(role == "admin", "Administrator credential required", 403)
            return self.gpu.register_pipeline(body)
        if route == "jobs" and body is not None:
            return self.submit(body, actor)
        if route == "jobs" and body is None:
            return [job for job in self.jobs.values() if job["owner"] == actor or role == "admin"]
        if route.startswith("jobs/"):
            parts = route.split("/")
            job = self.jobs.get(parts[1])
            check(job and (job["owner"] == actor or role == "admin"), "Unknown job", 404)
            if body is None and len(parts) == 2:
                return job
            if parts[2:] in (["pause"], ["resume"]) and body is not None:
                return dtm_pause.control(self, job, body, parts[2], actor)
            if parts[2:] == ["campaign"] and body is None:
                return campaign(self.jobs, job)
            if parts[2:] == ["retry"] and body is not None:
                return self.retry(job, body)
            if parts[2:] == ["reconcile"] and body == {}:
                check(role == "admin", "Administrator credential required", 403)
                check(not job.get("retry_key"), "Reconcile the latest retry", 409)
                self.reconcile(job)
                self.probe()
                return job
            check(parts[2:] == ["cancel"] and body == {}, "Invalid cancellation")
            return self.cancel(job)
        busy, paused, referenced, visible = [], [], set(), []
        for job in self.jobs.values():
            if job["state"] not in TERMINAL or job["state"] == "unknown" or job.get("retry_pending"):
                referenced.update(job["pool"].split("/"))
                for task in job["tasks"].values():
                    if task["state"] == "running":
                        slots = paused if job["state"] != "unknown" and dtm_pause.parked(task) else busy
                        slots.append(task["machine"])
            if role == "admin" or actor == job["owner"]:
                visible.append(job)
        inactive = [r["source_machine"] for r in self.reservations.rows
                    if r.get("inactive_since") and r["state"] in ("active", "waiting")]
        if body is not None:
            check(role == "admin", "Administrator credential required", 403)
            target = route.split("/")[1] if "/" in route else body.get("machine")
            if route.split("/")[0] in ("machines", "capacity-grants"):
                check(not isinstance(target, str) or target not in self.reservations.blocked,
                      "Release the machine reservation before changing capacity", 409)
            claims = self.gpu.claims().values()
            check(not any(route == "pools/" + (claim["pool"] or "") + "/members/remove"
                          and body.get("machine") == claim["machine"] for claim in claims),
                  "Cancel or finish the GPU reservation before detaching its selected worker", 409)
            reserved = [claim["machine"] for claim in claims if claim["state"] == "queued"]
            return self.inventory.change(route, body, actor, busy + paused + reserved + inactive, referenced)
        snapshot = self.inventory.snapshot(busy)
        for host, machine in snapshot["machines"].items():
            machine["paused"] = paused.count(host)
            machine["inactive"] = inactive.count(host) + machine["paused"]
        for host in self.reservations.held:
            if host in snapshot["machines"]:
                snapshot["machines"][host].update(status="performance hold", available=0)
        if self.direct:
            for machine, spec in snapshot["machines"].items():
                host = self.fleet.hosts.engine(machine)
                spec.update(compiler=host.compiler, linux_toolchain=host.expected["toolchain"])
        if role != "admin":
            snapshot.pop("recent")
        policies = {a: self.inventory.state["policies"][a] for a in self.users if a == actor or role == "admin"}
        if route == "policies":
            return policies
        if route == "pools":
            if role == "admin":
                snapshot["hardware"] = self.hardware.snapshot(snapshot, self.fleet.hosts.samples)
                for host in snapshot["hardware"]:
                    host["gpu"]["enabled"] = any(p in self.gpu.hosts for p in host["profiles"])
                snapshot["host_authority"] = self.authority
                if self.claims:
                    snapshot["host_claims"] = self.claims.snapshot()
                snapshot["gpu_claims"] = self.gpu.claims()
                snapshot["pipeline_options"] = self.gpu.pipeline_options()
            campaigns = {}
            for job in visible:
                if not job.get("retry_of") and (job.get("retry_key") or job.get("retry_lost")):
                    summary = campaign(self.jobs, job)
                    summary.pop("units")
                    campaigns[job["run_key"]] = summary
            return {**snapshot, "campaigns": campaigns, "policies": policies, "actor": actor, "scheduler": self.epoch, "role": role,
                    "offline_seconds": self.offline, "reservations": self.reservations.visible(actor, role == "admin"),
                    "reservation_mail_enabled": actor in self.reservations.mail,
                    "performance_hosts": [h for h in self.reservations.enabled if self.reservations.allowed(actor, h)],
                    "backend": "linux" if self.direct else "docker",
                    "jobs": visible, "cpu_plans": self.cpu_plans, "gpu_plans": self.gpu.catalog(), "platform": ", ".join(self.profiles),
                    "worker_image": None if self.direct else self.worker.image}
        if route == "allocations":
            return visible
        if route.startswith("allocations/"):
            ticket = route.partition("/")[2]
            match = next((job for job in visible if job["ticket"] == ticket), None)
            check(match, "Unknown allocation", 404)
            return match
        if route == "capacity-grants":
            return snapshot["grants"]
        kind, _, target = route.partition("/")
        table = {"pools": "pools", "machines": "machines", "capacity-grants": "grants"}.get(kind)
        check(table and target in snapshot[table], "Unknown resource", 404)
        return snapshot[table][target]
