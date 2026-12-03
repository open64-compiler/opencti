"""Browse repository tests and launch selections from retained native plans."""

from collections import defaultdict
from http import HTTPStatus
from pathlib import PurePosixPath
import re
import json
import subprocess
from threading import Event, Lock, Thread

from .adapters import native_dsl
from .adapters.regression_catalog import ResolutionError
from .api import APIError, Route
from .catalog import identity
from .distribution import CATALOG
from .ingest import BINARY_LIMIT, row
from .native_catalog import CAMPAIGN, pin_plan, prepare, require_runnable, retained_plan
from .native_harness import execute
from .records import StoreError
from .store import sha256

TICKET = "web-test-launch:"
REQUEST = re.compile(r"[0-9a-f]{32}")
SUFFIXES = {".c", ".cpp", ".cxx", ".cc", ".C", ".f", ".F", ".f90", ".F90", ".f95", ".F95", ".s", ".S", ".list"}


def repository_tests(root):
    """List tracked candidates using Git path casing, including legacy units."""
    if CATALOG.is_file():
        return json.loads(CATALOG.read_bytes())
    command = ["git", "-C", str(root)]
    raw = subprocess.check_output([*command, "ls-tree", "-r", "-z", "--name-only", "HEAD", "cti_groups"], timeout=10)
    files = {item.decode(errors="surrogateescape").removeprefix("cti_groups/")
             for item in raw.split(b"\0") if item}
    rows = {}
    units = defaultdict(list)
    for name in files:
        unit, has_source, source = name.partition("/Src/")
        if has_source:
            units[unit].append(source)
    for unit, names in units.items():
        if unit.startswith("Regression/"):
            candidates = {name for name in names if "/" not in name and PurePosixPath(name).suffix in SUFFIXES}
            lists = {f"{unit}/Src/{name}" for name in candidates if name.endswith(".list")}
            if f"{unit}/tmconfig.list" in files:
                lists.add(f"{unit}/tmconfig.list")
            for path in sorted(lists):
                content = subprocess.check_output([*command, "show", f"HEAD:cti_groups/{path}"], timeout=5)
                for line in content.decode(errors="replace").splitlines():
                    if not line.strip() or line.lstrip().startswith("#"):
                        continue
                    name, sep, members = line.partition(":")
                    if path.endswith("/tmconfig.list") and sep:
                        candidates.add(name.strip())
                    candidates.difference_update((members if sep else line).split())
            for name in candidates:
                rows[f"{unit}/{name}"] = unit
        else:
            rows[unit] = unit
    for name in files:
        if name.startswith("Perf/") and name.endswith("/tmconfig"):
            unit = name.rsplit("/", 1)[0]
            if not any(other.startswith(unit + "/") and other.endswith("/tmconfig") for other in files):
                rows[unit] = unit
    return rows


class TestLauncher:
    __test__ = False

    def __init__(self, root, store, sources, labels):
        self.store = store
        self.sources = sources
        self.labels = labels
        self.repository = repository_tests(root)
        self.lock = Lock()
        self.wake = Event()
        self.stop = Event()
        self.worker = Thread(target=self.work, daemon=True, name="opencti-test-launch")
        self.worker.start()

    def close(self):
        self.stop.set()
        self.wake.set()

    def available(self):
        compilers, tests, bindings = {}, {}, {}
        plans = set()
        for store in self.sources:
            records = store.records()
            plan_ids = {entry["data"].get("native_plan_id") for entry in records if entry["kind"] == "run"}
            plan_ids.update(entry["key"][0].removeprefix("native-plan:") for entry in records if
                            entry["kind"] == "pin" and entry["key"][0].startswith("native-plan:"))
            for plan_id in sorted(value for value in plan_ids if isinstance(value, str) and value not in plans):
                plan = retained_plan(store, plan_id)
                if plan.get("launch_parent_plan"):
                    continue
                plans.add(plan_id)
                for test in plan["tests"]:
                    tests[test["id"]] = test["unit"]
                try:
                    require_runnable(plan)
                except ResolutionError:
                    continue
                image = plan["image_id"]
                compilers[image] = self.labels.get(image, "Open64 · " + image[7:19])
                for test in plan["tests"]:
                    test_id = test["id"]
                    # Prefer the first reviewed plan containing the test for this image.
                    bindings.setdefault((test_id, image), (store, plan))
            for entry in records:
                if entry["kind"] == "test" and any(part.startswith(("CUDA/", "H20/")) for part in entry["key"][1:]):
                    test = entry["key"][1]
                    tests.setdefault(test, test.rpartition("/")[0] or "CUDA/H20")
        return compilers, {**self.repository, **tests}, bindings

    def catalog(self):
        compilers, tests, bindings = self.available()
        images = defaultdict(list)
        for test, image in bindings:
            images[test].append(image)
        return {"compilers": [{"id": image, "label": label} for image, label in compilers.items()],
                "tests": [{"id": test, "group": unit, "compilers": sorted(images[test])}
                          for test, unit in sorted(tests.items(), key=lambda item: (item[1].casefold(), item[0].casefold(), item[0]))]}

    def submit(self, body):
        ticket, image, tests = (body.get(key) for key in ("request_id", "compiler", "tests"))
        if (set(body) != {"request_id", "compiler", "tests"} or not isinstance(ticket, str) or not REQUEST.fullmatch(ticket)
                or not isinstance(image, str) or not isinstance(tests, list) or not 1 <= len(tests) <= 40
                or any(not isinstance(test, str) for test in tests) or len(set(tests)) != len(tests)):
            raise APIError(400, "invalid_selection", "Choose a compiler and 1–40 distinct tests.")
        request = {"compiler": image, "tests": sorted(tests)}
        with self.lock:
            previous = self.ticket(ticket)
            if previous:
                if previous["selection"] != request:
                    raise APIError(409, "request_changed", "This submission already has a different selection.")
                return self.status(ticket)
            _, _, bindings = self.available()
            by_plan = defaultdict(set)
            plans = {}
            for test in tests:
                match = bindings.get((test, image))
                if match is None:
                    raise APIError(409, "test_unavailable", f"{test} has no retained plan for the selected compiler.")
                store, plan = match
                plans[plan["id"]] = (store, plan)
                by_plan[plan["id"]].add(test)
            jobs = []
            for index, parent_id in enumerate(sorted(plans), 1):
                store, original = plans[parent_id]
                selected = [test for test in original["tests"] if test["id"] in by_plan[parent_id]]
                plan = {key: value for key, value in original.items() if key != "id"}
                plan.update(tests=selected, units=sorted({test["unit"] for test in selected}), launch_parent_plan=parent_id)
                packet = store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
                if sha256(packet) != plan["inputs_sha256"]:
                    raise StoreError("Selected input packet did not verify")
                pinned = pin_plan(self.store, packet, plan)
                campaign = native_dsl.CAMPAIGN if pinned["schema"] == native_dsl.PLAN else CAMPAIGN
                run_key = f"web-{ticket}-{index}"
                jobs.append({"run_key": run_key, "run_id": identity("run", [campaign, run_key]),
                             "plan_id": pinned["id"], "tests": [test["id"] for test in selected]})
            self.store.commit(TICKET + ticket, [row("annotation", [TICKET + ticket], {"jobs": jobs, "selection": request})])
            self.wake.set()
        return self.status(ticket)

    def ticket(self, ticket):
        return next((entry["data"] for entry in self.store.records()
                     if entry["kind"] == "annotation" and entry["key"] == [TICKET + ticket]), None)

    def status(self, ticket):
        data = self.ticket(ticket)
        if data is None:
            raise APIError(404, "launch_not_found", "This submission is unavailable.")
        records = self.store.records()
        runs = {identity("run", entry["key"]): entry["data"] for entry in records if entry["kind"] == "run"}
        errors = {entry["key"][0].removeprefix(TICKET + "error:"): entry["data"]["message"] for entry in records if
                  entry["kind"] == "annotation" and entry["key"][0].startswith(TICKET + "error:")}
        jobs = []
        for job in data["jobs"]:
            run = runs.get(job["run_id"])
            jobs.append({**job, "state": run["state"] if run else "queued", "error": errors.get(job["run_key"]),
                         "dashboard": "/?run=" + job["run_id"] if run else None})
        return {"id": ticket, "jobs": jobs}

    def work(self):
        while not self.stop.is_set():
            self.wake.clear()
            for entry in self.store.records():
                key = entry["key"][0]
                if entry["kind"] != "annotation" or not key.startswith(TICKET) or not REQUEST.fullmatch(key.removeprefix(TICKET)):
                    continue
                for job in self.status(key.removeprefix(TICKET))["jobs"]:
                    if self.stop.is_set():
                        return
                    if job["error"] or job["state"] not in ("queued", "planned", "running"):
                        continue
                    try:
                        if job["state"] == "queued":
                            prepare(self.store, job["plan_id"], job["run_key"])
                        execute(self.store, job["run_key"])
                    except (OSError, ValueError, StoreError) as exc:
                        if getattr(exc, "code", None) == "native_controller_busy":
                            continue
                        error = TICKET + "error:" + job["run_key"]
                        self.store.commit(error, [row("annotation", [error], {"message": str(exc)})])
            self.wake.wait(3)

    def resolve(self, path):
        if path == "/v1/test-launch/catalog":
            return Route(read=self.catalog)
        if path == "/v1/test-launch/submissions":
            return Route(write=self.submit, json_body=True)
        match = re.fullmatch(r"/v1/test-launch/submissions/([0-9a-f]{32})", path)
        if match:
            return Route(read=lambda: self.status(match[1]))
        return None
