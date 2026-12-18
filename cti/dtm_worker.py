"""Execution side of dTM. Java selects a machine, a worker runs a pinned assignment."""

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from .ingest import BINARY_LIMIT, row
from .native_catalog import LOCAL_PLAN, NATIVE_OPTIONS, PLAN, pin_plan, prepare, retained_plan
from .native_harness import execute, get_run, latest, request_cancel
from .snapshots import read_regular
from .store import Store, StoreError, atomic_write, canonical

GROUP = "opencti.dtm-unit-group/v1"
ASSIGNMENT = "dtm-assignment"
RECEIPT = "dtm-receipt"


@dataclass(frozen=True)
class Worker:
    """One execution slot bound to one immutable plan and a durable run identity."""

    store: Store
    plan_id: str
    run_key: str

    def prepare(self):
        try:
            run = get_run(self.store.records(), self.run_key)
        except ValueError as exc:
            if getattr(exc, "code", None) != "unknown_run":
                raise
            prepare(self.store, self.plan_id, self.run_key)
        else:
            if run["data"]["native_plan_id"] != self.plan_id:
                raise StoreError("dTM run key belongs to another plan")

    def cancel(self):
        return request_cancel(self.store, self.run_key)

    def run(self, cancel_requested=False):
        self.prepare()
        if cancel_requested:
            self.cancel()
        return execute(self.store, self.run_key)

    def monitor(self, cancelled):
        """Deliver Java cancellation to the harness, which collects partial evidence."""
        self.prepare()
        if cancelled():
            self.cancel()
            return execute(self.store, self.run_key)
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(execute, self.store, self.run_key)
            while not wait([result], timeout=0.1).done:
                if cancelled():
                    self.cancel()
                    break
            return result.result()


def unit_list(tasks):
    return "".join(f"{task}  {tasks[task]['unit']}\n" for task in sorted(tasks, key=int)).encode()


def enumeration(tests):
    return "".join(f"{test['id']}\n" for test in tests).encode()


def stage_group(store, plan_id, group, work, *, selected_units=None):
    """Export private per-unit stores, without giving workers the dashboard database."""
    if not work.is_absolute() or not re.fullmatch(r"[1-9][0-9]*", group):
        raise ValueError("Use a positive group and a new absolute dTM work directory")
    plan = retained_plan(store, plan_id)
    if plan["schema"] not in (PLAN, LOCAL_PLAN) or plan.get("options_reader") != NATIVE_OPTIONS:
        raise ValueError("dTM staging requires a pinned plan with native options")
    units = {unit: [] for unit in plan["units"]}
    for test in plan["tests"]:
        unit = test["unit"]
        if (unit not in units or re.search(r"[\s%]", test["id"]) or
                not (test["id"] == unit or test["id"].startswith(unit + "/")) or
                any(part in ("", ".", "..") for part in unit.split("/"))):
            raise ValueError("Invalid dTM unit or test name")
        units[unit].append(test)
    if not plan["tests"]:
        raise ValueError("The dTM group has no selected tests")
    packet = store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
    work.mkdir(mode=0o700)
    messages = work / "TMmsgs"
    messages.mkdir(mode=0o700)
    (work / "units").mkdir(mode=0o700)
    tasks = {}
    for unit, tests in units.items():
        if not tests or (selected_units is not None and unit not in selected_units):
            continue
        task = str(len(tasks) + 1)
        directory = work / "units" / task
        directory.mkdir(mode=0o700)
        state = Store.create(directory / "state")
        # Preserve all pinned settings and packet bytes. Only narrow the selection.
        child = {**plan, "units": [unit], "tests": tests}
        del child["id"]
        pinned = pin_plan(state, packet, child)
        tasks[task] = {"unit": unit, "plan_id": pinned["id"], "run_key": uuid4().hex}
        binding = {"group": group, "task": task, "parent_plan_id": plan_id, **tasks[task]}
        state.commit(ASSIGNMENT, [row("annotation", [ASSIGNMENT], binding)])
        atomic_write(messages / f"enumfile.{task}", enumeration(tests), mode=0o600)
    if selected_units is not None and {t["unit"] for t in tasks.values()} != selected_units:
        raise ValueError("Retry selection differs from the original group")
    manifest = {"schema": GROUP, "group": group, "parent_plan_id": plan_id, "tasks": tasks}
    atomic_write(work / "TMUnits", unit_list(tasks), mode=0o600)
    # Publish last. An interrupted stage cannot become a dispatchable group.
    atomic_write(work / "dtm-group.json", canonical(manifest), mode=0o600)
    return manifest


def classic_results(attempts):
    config = Path(__file__).resolve().parents[1] / "conf/TestResultTypes.conf"
    labels = {line.partition("@")[0] for line in config.read_text().splitlines() if "@" in line}
    lines = []
    for attempt in attempts:
        tag = {"passed": "SuccessExec", "cancelled": "Cancelled"}.get(attempt["status"], attempt["tag"])
        if tag not in labels:
            tag = "DriverInternalError"
        lines.append(f"{attempt['test']} {tag}\n")
    return "".join(lines).encode()


def publish(path, data):
    if not os.path.lexists(path):
        atomic_write(path, data, mode=0o600)
    elif read_regular(path) != data:
        raise StoreError("Conflicting saved dTM evidence at " + str(path))


def run_assignment(work, group, task, unit, stop, log, *, pipes=None):
    """Consume the existing UnitTask.java identity without accepting a command."""
    manifest = json.loads(read_regular(work / "dtm-group.json"))
    if (not isinstance(manifest, dict) or manifest["schema"] != GROUP or manifest["group"] != group
            or task not in manifest["tasks"] or manifest["tasks"][task]["unit"] != unit
            or read_regular(work / "TMUnits") != unit_list(manifest["tasks"])):
        raise ValueError("Assignment differs from the staged dTM group")
    entry = manifest["tasks"][task]
    directory = work / "units" / task
    messages = work / "TMmsgs"
    for path in (work / "units", directory, directory / "state", messages):
        if path.is_symlink() or not path.is_dir():
            raise ValueError("Expected private dTM task directories")
    worker = Worker(Store(directory / "state"), entry["plan_id"], entry["run_key"])
    plan = retained_plan(worker.store, worker.plan_id)
    if (plan.get("options_reader") != NATIVE_OPTIONS or plan["units"] != [unit]
            or not plan["tests"] or any(t["unit"] != unit for t in plan["tests"])
            or read_regular(messages / f"enumfile.{task}") != enumeration(plan["tests"])):
        raise ValueError("Assignment differs from the staged dTM selection")
    marker = messages / f"dtm_cancel.{task}"
    receipt = directory / "receipt.json"
    output = messages / f"result.{task}"
    with os.fdopen(os.open(directory / "dispatch.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = {"group": group, "task": task, "parent_plan_id": manifest["parent_plan_id"], **entry}
        records = worker.store.records()
        assignment = latest(records, "annotation", [ASSIGNMENT])
        if not assignment or binding != assignment["data"]:
            raise StoreError("Dispatch differs from the pinned dTM assignment")
        # Journal first. Retry publication, even without Docker, after an interrupted delivery.
        previous = latest(records, "annotation", [RECEIPT])
        if previous:
            result = previous["data"]
        else:
            if os.path.lexists(output) or os.path.lexists(receipt):
                raise StoreError("Unexpected results without a matching dTM journal")
            print(f"Running {group}:{task}:{unit} as {worker.run_key}", file=log, flush=True)
            def cancelled():
                return stop.is_set() or os.path.lexists(marker)

            if pipes:
                from .dtm_transfer import UnitTransfer
                worker.prepare()
                returned = UnitTransfer(worker.store, plan, directory, pipes, cancelled).run(worker.run_key)
            else:
                returned = worker.monitor(cancelled)
            result = {**binding, **returned}
            worker.store.commit(RECEIPT, [row("annotation", [RECEIPT], result)])
        publish(receipt, canonical(result))
        publish(output, classic_results(result["attempts"]))
        print(f"Collected {len(result['attempts'])} tests in {receipt}", file=log)
        return 5 if any(item["status"] == "cancelled" for item in result["attempts"]) else 0
