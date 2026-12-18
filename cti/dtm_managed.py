"""Local managed Java dTM deployment with one private pipe and staged Python workers."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from .api import APIError, Route, equal, header
from .backends.docker import DockerWorker
from .dtm_containers import Fleet
from .worker_profiles import worker_for
from .dtm_pools import Inventory, check, name, save
from .dtm_worker import classic_results, stage_group, RECEIPT
from .ingest import BINARY_LIMIT
from .native_catalog import CAMPAIGN, retained_plan, NATIVE_OPTIONS
from .native_harness import latest
from .records import references, SHA256, identity
from .snapshots import read_regular
from .store import Store, canonical, sha256

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"completed", "incomplete", "cancelled", "unknown", "failed"}


def launch(work, task, binding, endpoint, timeout):
    """Only the installed entry point receives the fixed Java assignment."""
    directory = work / "units" / task
    args = [sys.executable, "-B", str(ROOT / "dtm/bin/dtm_runUTM.py"),
            "-id=" + binding["identity"], "-w=" + str(work)]
    save(directory / "allocation.json", binding)
    save(work / "TMmsgs" / ("dTMcmdline." + task), args)
    pipes = (endpoint.process.stdout.fileno(), endpoint.process.stdin.fileno())
    result = subprocess.run([*args, "--unit-pipes", *map(str, pipes)], pass_fds=pipes,
                            timeout=timeout, capture_output=True, cwd=directory)
    if endpoint.process.wait(timeout=10) != 0:
        return -1
    (directory / "dispatch.log").write_bytes(result.stdout + result.stderr)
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
            "machine": task["machine"], "generation": job["generation"], "ticket": job["ticket"]}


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
                  and dispatch["container_id"] == task["endpoint"]["container"]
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


def restore(store, root, job):
    """Reconcile confirmed returns after a controller interruption. Never infer a start."""
    work = root / job["ticket"]
    for tid, task in job["tasks"].items():
        if task["state"] != "running":
            continue
        try:
            returned = json.loads(read_regular(work / "units" / tid / "returned.json"))
            check(returned["dispatch"] in (0, 5), "Unconfirmed return")
            task["dispatch"] = returned["dispatch"]
            receipt = collect(store, work, job, tid)
            task.update(state=receipt["state"], attempts=receipt["attempts"], run_id=receipt["run_id"])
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
        credentials = root / "config.json"
        for path in (root, credentials):
            check(not path.is_symlink() and path.stat().st_uid == os.getuid()
                  and not path.stat().st_mode & 0o077, "Use a private pool directory and credentials")
        self.config = json.loads(credentials.read_bytes())
        for role in ("admin", "client"):
            check(isinstance(self.config, dict) and isinstance(self.config.get(role), dict)
                  and isinstance(self.config[role].get("token"), str), "Invalid pool credential")
            name(self.config[role].get("actor"))
            check(re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", self.config[role]["token"]), "Invalid pool credential")
        check(self.config["admin"]["token"] != self.config["client"]["token"], "Use distinct pool credentials")
        check(self.config["admin"]["actor"] != self.config["client"]["actor"], "Use distinct pool actors")
        self.worker = DockerWorker(self.config.get("worker_image"), platform="linux/arm64")
        scheduler = DockerWorker(self.config.get("scheduler_image"), platform="linux/arm64")
        scheduler.verify_runtime()
        self.owner = (root / "controller.lock").open("a")
        fcntl.flock(self.owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = root / "binding.json"
        expected = {"store": sha256(str(store.root.resolve()).encode()), "worker": self.worker.image}
        if binding.exists():
            check(json.loads(binding.read_bytes()) == expected, "Pool spool belongs to another store or worker image")
        else:
            save(binding, expected)
        self.generation = uuid4().hex
        self.lock, self.stop = Lock(), Event()
        self.jobs, self.executions = {}, {}
        self.journal = root / "jobs.json"
        if self.journal.exists():
            self.jobs = json.loads(self.journal.read_bytes())
            for job in self.jobs.values():
                if job["state"] not in TERMINAL or job["state"] == "unknown":
                    restore(store, root, job)
            save(self.journal, self.jobs)
        self.error = None
        self.pool = ThreadPoolExecutor(max_workers=64)
        self.fleet = Fleet(self.worker, self.generation)
        with (root / "scheduler.log").open("ab") as log:
            self.java = subprocess.Popen(["docker", "run", "--rm", "-i", "--pull=never", "--network", "none",
                                          "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                                          "--entrypoint", "java", scheduler.image, "-cp", "/opt/opencti-dtm/classes",
                                          "ManagedPool"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
        try:
            self.inventory = Inventory(root, self.command, self.fleet)
            self.probe()
            self.thread = Thread(target=self.pump, daemon=True)
            self.thread.start()
        except Exception:
            self.close()
            raise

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

    def probe(self):
        inv = self.inventory
        inv.sample = int(time.time())
        try:
            self.worker.verify_runtime()
            previous = self.fleet.faults.copy()
            self.fleet.reconcile(inv.state)
            if previous != self.fleet.faults:
                inv.apply()
            inv.healthy_until = inv.sample + 30
        except ValueError:
            inv.healthy_until = 0
        if any(job["state"] == "unknown" for job in self.jobs.values()):
            inv.healthy_until = 0
        self.command("HEALTH", inv.healthy_until)

    def submit(self, body, actor):
        check(set(body) == {"pool", "plan", "run_key"}, "Supply pool, plan and run_key")
        key, plan_id = body["run_key"], body["plan"]
        check(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key)
              and isinstance(plan_id, str) and SHA256.fullmatch(plan_id), "Invalid run key or plan ID")
        selection = body["pool"]
        if key in self.jobs:
            job = self.jobs[key]
            check(all(job[k] == v for k, v in {**body, "owner": actor}.items()), "Run key conflict", 409)
            return job
        check(isinstance(selection, str) and len(selection.split("/")) <= 2
              and all(name(p) in self.inventory.state["pools"] for p in selection.split("/")), "Unknown pool")
        check(self.inventory.applied == self.inventory.state["revision"], "Inventory acknowledgement pending", 409)
        check(self.inventory.healthy_until > time.time(), "No fresh runtime probe", 409)
        plan = retained_plan(self.store, plan_id)
        check(plan.get("options_reader") == NATIVE_OPTIONS and plan["image_id"] == self.worker.image
              and plan.get("platform") == "linux/arm64"
              and all(t.get("driver", "regression") == "regression" for t in plan["tests"]),
              "Choose a pinned native regression plan matching this pool")
        ticket = uuid4().hex
        work = self.root / ticket
        reply = self.command("OPENGRP", actor, 2, selection, "Linux", "aarch64", "null", 0,
                             "scheduler.log", "native", "None", ticket, ticket, 1)
        group = reply.split("%")[1]
        try:
            tasks = stage_group(self.store, plan_id, group, work)["tasks"]
            for tid, task in tasks.items():
                ident = f"{group}:{tid}:" + task["unit"]
                check(self.command("RUN", ticket, tid, task["unit"]) == "ACCEPT%" + ident, "Invalid Java task")
                task.update(identity=ident, state="queued")
        except Exception:
            self.command("DROP", ticket)
            raise
        job = self.jobs[key] = {**body, "owner": actor, "group": group, "generation": self.generation,
                                "ticket": ticket, "tasks": tasks, "state": "unknown"}
        save(self.journal, self.jobs)
        check(self.command("CLSGRP", ticket) == "GRPQUEUED%" + group, "Uncertain group close", 503)
        job["state"] = "queued"
        save(self.journal, self.jobs)
        return job

    def cancel(self, job):
        if job["state"] not in TERMINAL:
            for tid in job["tasks"]:
                (self.root / job["ticket"] / "TMmsgs" / ("dtm_cancel." + tid)).touch()
            self.command("KILL", job["ticket"])
            for tid in job["tasks"]:
                endpoint = self.fleet.active.get((job["ticket"], tid))
                if endpoint:
                    endpoint.cancel()
            job["state"] = "cancelling"
            save(self.journal, self.jobs)
        return job

    def tick(self):
        if time.time() - self.inventory.sample > 10:
            self.probe()
        active = {j["ticket"]: j for j in self.jobs.values() if j["state"] not in TERMINAL}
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
                task["grant_generation"] = int(grant)
                task.update(machine=value, state="running", started=time.time())
                if job["state"] != "cancelling":
                    job["state"] = "running"
                plan = retained_plan(self.store, job["plan"])
                worker = worker_for(plan)
                try:
                    endpoint = self.fleet.bind((ticket, tid), value, worker)
                except (ValueError, OSError, subprocess.SubprocessError):
                    task["error"] = "Assigned Docker worker unavailable"
                    self.fleet.release((ticket, tid))
                    self.inventory.apply()
                    self.command("COMPLETE", ticket, ident, -1)
                    continue
                task["endpoint"] = {"container": endpoint.id, "worker_pid": endpoint.pid,
                                    "engine": endpoint.engine, "image": worker.image,
                                    "program": endpoint.program, "endpoint_sha256": endpoint.endpoint}
                save(self.journal, self.jobs)
                binding = allocation(job, task)
                count = sum(t["unit"] == task["unit"] for t in plan["tests"])
                timeout = 30 + count * (worker.limits["timeout_seconds"] + 10)
                self.executions[ticket, tid] = self.pool.submit(launch, work, tid, binding, endpoint, timeout)
            else:
                task.update(state="failed", finished=time.time(), dispatch=int(value))
                try:
                    if value in ("0", "5"):
                        receipt = collect(self.store, work, job, tid)
                        task.update(state=receipt["state"], attempts=receipt["attempts"], run_id=receipt["run_id"],
                                    transfer_sha256=receipt["transfer_sha256"])
                except (OSError, ValueError, KeyError, TypeError):
                    task["error"] = "Evidence verification failed. Retained the worker store."
                save(self.journal, self.jobs)
        for (ticket, tid), result in list(self.executions.items()):
            if result.done():
                task = active[ticket]["tasks"][tid]
                code = -1 if result.exception() else result.result()
                self.fleet.release((ticket, tid))
                self.inventory.apply()
                self.command("COMPLETE", ticket, task["identity"], code)
                del self.executions[ticket, tid]
        for ticket, job in active.items():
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
        self.java.stdin.close()
        try:
            self.java.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.java.terminate()
            self.java.wait()
        self.java.stdout.close()
        self.pool.shutdown(wait=True)
        self.fleet.close()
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
        role = next((r for r in ("admin", "client") if equal(token, self.config[r]["token"])), None)
        check(role, "Enter a pool credential", 401)
        actor = self.config[role]["actor"]

        def call(body=None):
            with self.lock:
                try:
                    check(not self.error and self.java.poll() is None, "Scheduler unavailable. Inspect the spool.", 503)
                    return json.loads(canonical(self.request(route, actor, role, body)))
                except APIError:
                    raise
                except (KeyError, TypeError, ValueError) as exc:
                    raise APIError(400, "dtm_invalid", "Invalid pool request or unavailable plan") from exc
                except OSError as exc:
                    raise APIError(503, "dtm_unavailable", "Check the scheduler and private spool") from exc

        def authorize(headers):
            if browser:
                policy.authorize(headers)
            if not (route == "jobs" or route.startswith("jobs/")):
                check(role == "admin", "Administrator credential required", 403)

        return Route(read=call, write=call, authorize=authorize, json_body=True)

    def request(self, route, actor, role, body):
        if route == "jobs" and body is not None:
            return self.submit(body, actor)
        if route.startswith("jobs/"):
            parts = route.split("/")
            job = self.jobs.get(parts[1])
            check(job and (job["owner"] == actor or role == "admin"), "Unknown job", 404)
            if body is None and len(parts) == 2:
                return job
            check(parts[2:] == ["cancel"] and body == {}, "Invalid cancellation")
            return self.cancel(job)
        busy, referenced, visible = [], set(), []
        for job in self.jobs.values():
            if job["state"] not in TERMINAL or job["state"] == "unknown":
                referenced.update(job["pool"].split("/"))
                busy.extend(t["machine"] for t in job["tasks"].values() if t["state"] == "running")
            if role == "admin" or actor == job["owner"]:
                visible.append(job)
        if body is not None:
            check(role == "admin", "Administrator credential required", 403)
            return self.inventory.change(route, body, actor, busy, referenced)
        snapshot = self.inventory.snapshot(busy)
        if role != "admin":
            snapshot.pop("recent")
        if route == "pools":
            return {**snapshot, "scheduler": self.generation, "role": role,
                    "jobs": visible, "worker_image": self.worker.image}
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
