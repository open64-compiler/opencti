"""Browse repository tests and launch selections from retained native plans."""

from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
import fcntl
import json
from pathlib import PurePosixPath
import shlex
import re
import subprocess
from threading import Event, Thread

from . import demo_launch, dtm_provider
from .adapters import native_dsl
from .adapters.native_recipe import build_recipe
from .adapters.regression_catalog import ResolutionError
from .api import APIError, Route
from .backends.docker import DockerWorker, PLATFORM, WorkerError, WORKER_LABEL as LOCAL_LABEL
from .catalog import identity
from . import compiler_baselines as baselines
from .distribution import CATALOG
from .ingest import BINARY_LIMIT, row
from .launch_h20 import CAMPAIGN as H20_CAMPAIGN, H20Queue, POLL_SECONDS, QUEUE
from .launch_options import DEFAULT_PRESET, LEVELS, check_flags, flags_from_text
from .native_catalog import CAMPAIGN, NATIVE_OPTIONS, pin_plan, prepare, require_runnable, retained_plan
from .native_harness import CANCEL_PREFIX as NATIVE_CANCEL, execute
from .records import SHA256, StoreError
from .snapshots import archive_entries, pack
from .store import canonical, sha256
from .test_inventory import TestInventory
from .worker_checks import check

TICKET = "web-test-launch:"
SAVED_GROUP = "web-test-group:"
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
    def content(path):
        return subprocess.check_output([*command, "show", f"HEAD:cti_groups/{path}"], timeout=5)

    return tracked_tests(files, content)


def tracked_tests(files, read):
    """Use the same case and source-list rules for a checkout or a Git snapshot."""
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
                content = read(path)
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


LOCAL = "local"
ACTIVE = {"queued", "planned", "submitting", "running", "collecting", "unknown", "cancelling"}
CANCEL_REQUEST = "web-test-launch:cancel:"
CANCELLED_BEFORE_REMOTE = "web-test-launch:cancelled:"


def can_override(test):
    extension = test.get("regression_extension")
    return (not test.get("compile_only") and (not extension or extension.get("allow_overrides", False))
            and test.get("driver", "regression") in {"regression", "application"})


def enrollment_binding(test, machine, compiler, preset, plan):
    # The content-addressed plan includes its exact Git review or generation.
    return sha256(canonical([test, machine, compiler, preset, plan["id"]]))


def selected_native_plan(store, original, selected, compiler, preset, optimization, flags):
    plan = {key: value for key, value in original.items() if key != "id"}
    packet = store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
    if sha256(packet) != plan["inputs_sha256"]:
        raise StoreError("Selected input packet did not verify")
    files = archive_entries(packet, allow_links=True)
    suite = sha256(pack({name: entry for name, entry in files.items() if name not in {"run.opt", "extra.opt"}}))
    tests = []
    for test in original["tests"]:
        if test["id"] not in selected:
            continue
        options = dict(test["options"])
        if optimization:
            options["OPT_LEVEL"] = {"value": optimization, "origin": "web submission"}
        values = {key: entry["value"] for key, entry in options.items() if key != "COMPILER_VERSION"}
        scope_inputs = [suite, plan.get("options_reader"), values, test.get("recipe"), flags]
        if plan.get("compile_profile"):
            scope_inputs.append(plan["compile_profile"])
        scope = sha256(canonical(scope_inputs))
        tests.append({**test, "options": options, "launch_flags": flags, "launch_comparison": scope})
        if "enrollment_contract" in test:
            # Recheck after overrides before publishing a ticket or a derived plan.
            build_recipe(tests[-1], files, native_only=True)
    plan.update(tests=tests, units=sorted({test["unit"] for test in tests}), launch_parent_plan=original["id"],
                baseline_root=original.get("baseline_root", original["id"]),
                baseline_generation=original.get("baseline_generation", original["id"]),
                launch_settings={"compiler": compiler, "target_machine": LOCAL_LABEL, "target_id": LOCAL, "options": {"Preset": preset,
                                 "Optimization": "-O" + optimization if optimization else "Preset default",
                                 "Compiler flags": " ".join(flags)}})
    if plan.get("compile_profile"):
        plan["launch_settings"]["options"]["Scope"] = "Compile only"
    return packet, plan


class TestLauncher:
    __test__ = False

    def __init__(self, root, store, sources, labels, presets=None, h20=None, remote=None, *,
                 demo=False, result_prefix="", riscv=None, catalog_only=False, providers=(), inventory_sources=None, dtm=None):
        self.store = store
        self.sources = sources
        self.inventory_sources = inventory_sources
        self.labels = labels
        self.docker_checks = {}
        self.presets = presets or {}
        self.h20 = h20
        self.dtm = dtm
        self.demo = demo
        self.external_providers = (*providers, riscv) if riscv is not None else tuple(providers)
        self.catalog_only = catalog_only
        self.result_prefix = result_prefix
        self.queued_providers = {} if demo else {QUEUE: H20Queue(store, remote)}
        self.git_sources = None
        self.repository = {} if demo else repository_tests(root)
        kinds = () if catalog_only else ("demo",) if demo else (
            LOCAL, *self.queued_providers, *((dtm_provider.TARGET,) if dtm else ()))
        self.wake = {kind: Event() for kind in kinds}
        self.stop = Event()
        if self.demo:
            try:
                self.save_group(demo_launch.SAMPLE_GROUP)
            except APIError as error:
                if error.code not in ("group_exists", "request_changed"):
                    raise
        for kind in self.wake:
            Thread(target=self.work, args=(kind,), daemon=True, name="opencti-launch-" + kind).start()

    def close(self):
        self.stop.set()
        for event in self.wake.values():
            event.set()

    def available(self, queued_catalog=None, inventory=None):
        if self.demo:
            machine = demo_launch.MACHINE["id"]
            compilers = {(machine, key): label for key, label in demo_launch.COMPILERS.items()}
            choices = {(test, machine, compiler, DEFAULT_PRESET): ("demo", None, None, False)
                       for test in demo_launch.TESTS for compiler in demo_launch.COMPILERS}
            return compilers, demo_launch.TESTS, choices
        sources = self.git_sources.active() if self.git_sources else {}
        compilers, tests, bindings = {}, {key: row["unit"] for key, row in sources.items()}, {}
        if inventory is not None:
            for test, source in sources.items():
                inventory.add(test)["git_source"] = source
        seen = set()
        registered = {}
        for store, records in self.plan_sources(inventory):
            if store.root == self.store.root:
                registered = {entry["data"]["image"]: version
                              for version, entry in baselines.annotations(records, baselines.BUILD).items()}
            prefix = "native-plan:"
            plan_ids = [record["key"][0].removeprefix(prefix) for record in records
                        if record["kind"] == "pin" and record["key"][0].startswith(prefix)]
            # Keep unnamed plans as the default when a named alternative is also available.
            plan_ids.sort(key=lambda plan_id: (plan_id in self.presets, plan_id))
            for plan_id in plan_ids:
                if plan_id in seen:
                    continue
                plan = retained_plan(store, plan_id, records)
                if plan.get("launch_parent_plan"):
                    continue
                seen.add(plan_id)
                for test in plan["tests"]:
                    tests[test["id"]] = test["unit"]
                image = plan["image_id"]
                compilers[LOCAL, image] = registered.get(image, self.labels.get(image, "Worker image · " + image[7:19]))
                try:
                    require_runnable(plan)
                except ResolutionError as exc:
                    if inventory is not None:
                        for test in plan["tests"]:
                            inventory.checks.setdefault(test["id"], []).append(
                                {"machine": LOCAL, "compiler": image, **check("blocked", exc.code, str(exc))})
                    continue
                targets = (LOCAL,)
                if self.dtm and dtm_provider.eligible(plan):
                    targets += (dtm_provider.TARGET,)
                    compilers[dtm_provider.TARGET, image] = compilers[LOCAL, image]
                for test in plan["tests"]:
                    test_id = test["id"]
                    source = sources.get(test_id) or sources.get(test["unit"])
                    if source and plan.get("git_source", {}).get("review") != source["review"]:
                        continue
                    profile = plan.get("compile_profile")
                    options = (f"Compile only · {profile['name']}",) if profile else (
                        DEFAULT_PRESET, *sorted(self.presets.get(plan_id, ())))
                    for preset in options:
                        for target in targets:
                            bindings.setdefault((test_id, target, image, preset), (target, store, plan, can_override(test)))
        if queued_catalog is None and self.h20 is not None:
            queued_catalog = self.h20.catalog()
        if queued_catalog is not None:
            tests.update(queued_catalog["tests"])
            compilers.update({(entry["machine"], entry["id"]): entry["label"]
                              for entry in queued_catalog["compilers"]})
            for test, offered in queued_catalog["choices"].items():
                if test in sources:
                    continue
                for choice in offered:
                    key = (test, choice["machine"], choice["compiler"], choice["preset"])
                    bindings[key] = (QUEUE, None, None, choice["editable"])
        return compilers, {**self.repository, **tests}, bindings

    def plan_sources(self, inventory):
        if inventory is not None:
            for _, _, catalog in inventory.views:
                if not catalog.unavailable_objects:
                    yield catalog.store, catalog.records
            return
        for store in self.sources:
            try:
                yield store, store.records()
            except (OSError, StoreError):
                continue

    def catalog(self):
        return self.browse()[0]

    def inventory(self):
        return (TestInventory(self.inventory_sources) if self.inventory_sources is not None
                else TestInventory.for_stores(self.sources))

    def enrollment(self, review):
        """Look up selected bindings, excluding unrelated plans with the same test names."""
        if review["state"] != "ready" or review.get("promotion"):
            raise APIError(409, "generation_unavailable", "Stage the reviewed enrollment before checking the catalog.")
        inventory = self.inventory()
        try:
            _, _, bindings = self.available(inventory=inventory)
        except (OSError, StoreError) as error:
            raise APIError(503, "catalog_unavailable", "Could not verify the native plan catalog.") from error
        unit = review["unit"]
        enrolled = review.get("enrollment", {}).get("test")
        tests, links = set(), {}
        for (test, machine, compiler, preset), (target, _, plan, _) in bindings.items():
            if (plan and plan.get("adoption_generation") == review["id"]
                    and (not enrolled or test == enrolled)
                    and (test == unit or test.startswith(unit + "/"))):
                tests.add(test)
                if not self.catalog_only and self.binding_status(target, compiler)["state"] == "eligible":
                    links.setdefault(test, enrollment_binding(test, machine, compiler, preset, plan))
        return {"tests": sorted(tests), "bindings": links,
                "catalog_only": self.catalog_only, "partial": bool(inventory.unavailable)}

    def browse(self):
        inventory = self.inventory()
        queued_catalog = self.h20.catalog() if self.h20 is not None else None
        compilers, tests, bindings = self.available(queued_catalog, inventory)
        inventory.register(tests)
        choices = defaultdict(list)
        for (test, machine, compiler, preset), (target, _, plan, editable) in bindings.items():
            status = self.binding_status(target, compiler)
            inventory.checks.setdefault(test, []).append(
                {"machine": machine, "compiler": compiler, "preset": preset, **status})
            if status["state"] == "eligible":
                source = plan and plan.get("git_source", {}).get("review")
                choices[test].append({"machine": machine, "compiler": compiler, "preset": preset, "editable": editable,
                                      **({"binding": enrollment_binding(test, machine, compiler, preset, plan)}
                                         if plan and (plan.get("adoption_generation") or source) else {}),
                                      **({"source_review": source} if source else {}),
                                      **({"scope": "compile-only"} if plan and plan.get("compile_profile") else {})})
        default_machine = LOCAL
        if self.demo:
            machines = [{**demo_launch.MACHINE, "simulated": True,
                         "unavailable": "This test has no registered demo recipe."}]
            default_machine = demo_launch.MACHINE["id"]
        else:
            machines = [{"id": LOCAL, "label": LOCAL_LABEL, "platform": PLATFORM,
                         "flags_hint": "Examples include -g and -fno-inline.",
                         "unavailable": "No qualified local Docker plan for this test and selection.",
                         "status": check("unchecked", "docker_not_checked", "Docker engine and image are checked before launch."),
                         **({} if self.catalog_only else {"probe_url": "/v1/test-launch/probe"})}]
            if self.dtm:
                machines.append(self.dtm.machine(not self.catalog_only))
            if queued_catalog:
                machines.extend(queued_catalog["machines"])
                default_machine = queued_catalog["default_machine"] or LOCAL

        labels = [{"machine": machine, "id": key, "label": label,
                   **(self.docker_checks[key] if machine in (LOCAL, dtm_provider.TARGET) and key in self.docker_checks else {})}
                  for (machine, key), label in compilers.items()]
        availability, statuses = {}, []
        for provider in self.external_providers:
            offered = provider.catalog()
            for machine in offered["machines"]:
                machines.append(machine)
                if "status" in machine:
                    statuses.append(machine["status"])
            labels.extend(offered["compilers"])
            inventory.register(offered.get("tests", {}))
            availability.update(offered.get("availability", {}))
            for test, checks in offered.get("case_checks", {}).items():
                inventory.add(test)
                inventory.checks.setdefault(test, []).extend(checks)
            for test, options in offered["choices"].items():
                inventory.add(test)
                if not inventory.tests[test].get("git_source"):
                    choices[test].extend(options)
        if self.catalog_only:
            choices.clear()

        entries = []
        for entry in inventory.ordered():
            test = entry["id"]
            options = choices[test]
            if entry.get("git_source") and not options:
                availability[test] = ("No qualified plan for enrolled Git revision "
                                      + entry["git_source"]["revision"][:12] + ". Resolve this source review first.")
            if self.catalog_only:
                reason = "Submission disabled for this results-only service."
                checks = []
            else:
                checks = inventory.checks.get(test, [])
                reason = ("Runnable with matching configuration" if options else
                          availability.get(test, "No qualified execution plan. Retained results remain available."))
            entries.append({**entry, "choices": options, "checks": checks, "availability": reason})

        return {"machines": machines, "default_machine": default_machine, "demo": self.demo,
                "catalog_only": self.catalog_only, "worker_status": statuses[0] if len(statuses) == 1 else None,
                "inventory_problems": [f"{label} is unavailable. Its retained inventory could not be verified."
                                       for _, label, _ in inventory.unavailable],
                "compilers": labels, "default_preset": DEFAULT_PRESET, "tests": entries}, inventory

    def binding_status(self, target, compiler):
        if target in (LOCAL, dtm_provider.TARGET):
            observation = self.docker_checks.get(compiler, {})
            connection = observation.get("connection", {})
            profile = observation.get("status", {})
            if connection.get("state") == "unreachable":
                return {**connection, "state": "blocked"}
            if profile.get("state") == "blocked":
                return profile
            if target == dtm_provider.TARGET:
                return self.dtm.readiness()
            return check("eligible", "local_plan", "Registered plan. Docker and compiler checks run before execution.")
        if target == QUEUE:
            return check("eligible", "registered_slurm_recipe",
                         "Eligible to queue. The worker checks GPU and CUDA prerequisites after allocation.")
        return check("eligible", "demo_recipe", "Registered demo recipe. Results are simulated.")

    @staticmethod
    def saved_groups(records):
        groups = [
            {"id": record["key"][0].removeprefix(SAVED_GROUP), **record["data"]}
            for record in records
            if record["kind"] == "annotation" and record["key"][0].startswith(SAVED_GROUP)
        ]
        return sorted(groups, key=lambda group: group["name"].casefold())

    def groups(self):
        return {"groups": self.saved_groups(self.store.records())}

    def save_group(self, body):
        if self.catalog_only: raise APIError(403,"submission_disabled","This service exposes inventory only; execution is disabled.")
        request, name, tests = (body.get(field) for field in ("request_id", "name", "tests"))
        if (set(body) != {"request_id", "name", "tests"}
                or not isinstance(request, str) or not REQUEST.fullmatch(request)
                or not isinstance(name, str) or not name.strip() or len(name.strip()) > 80
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or not isinstance(tests, list) or not 1 <= len(tests) <= 40
                or any(not isinstance(test, str) for test in tests) or len(set(tests)) != len(tests)):
            raise APIError(400, "invalid_group", "Name the group and choose 1–40 distinct tests.")
        group = {"id": request, "name": name.strip(), "tests": sorted(tests)}
        with (self.store.root / ".web-launch-groups.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            groups = self.saved_groups(self.store.records())
            for saved in groups:
                if saved["id"] == request:
                    if saved == group:
                        return saved
                    raise APIError(409, "request_changed", "This request already saved a different group.")
                if saved["name"].casefold() == group["name"].casefold():
                    raise APIError(409, "group_exists", "A saved test group already uses that name.")
            _, _, bindings = self.available()
            registered = {test for test, _, _, _ in bindings}
            for provider in self.external_providers:
                registered.update(provider.catalog()["choices"])
            if set(tests) - registered:
                raise APIError(409, "test_unavailable", "Some selected tests no longer have a registered launch plan.")
            key = SAVED_GROUP + request
            self.store.commit(key, [row("annotation", [key], {"name": group["name"], "tests": group["tests"]})])
        return group

    def launch_selection(self, body):
        compiler, tests = (body.get(key) for key in ("compiler", "tests"))
        machine = body.get("machine", LOCAL)
        preset = body.get("preset", DEFAULT_PRESET)
        optimization = body.get("optimization", "")
        digests = {"binding", "git_bindings"} & body.keys()
        if (set(body) - digests - {"machine", "compiler", "tests", "preset", "optimization", "flags", "comparison_baselines"}
                or any(self.demo or not isinstance(body[key], str) or not SHA256.fullmatch(body[key]) for key in digests)
                or not isinstance(machine, str) or not isinstance(compiler, str) or not isinstance(preset, str)
                or optimization not in LEVELS
                or not isinstance(tests, list) or not 1 <= len(tests) <= 40
                or any(not isinstance(test, str) for test in tests) or len(set(tests)) != len(tests)):
            raise APIError(400, "invalid_selection", "Choose a compiler, valid options, and 1–40 distinct tests.")
        chosen = baselines.requested_aliases(body.get("comparison_baselines", []))
        if chosen and (machine not in baselines.TARGETS or self.demo or self.catalog_only):
            raise APIError(409, "baseline_target_unsupported", "Named baselines require Local Docker or Java dTM.")
        flags = flags_from_text(body.get("flags", ""))
        return {"machine": machine, "compiler": compiler, "tests": sorted(tests), "preset": preset,
                "optimization": optimization, "flags": flags,
                **{key: body[key] for key in digests},
                **({"comparison_baselines": chosen} if chosen else {})}

    def submit(self, body):
        if self.catalog_only: raise APIError(403,"submission_disabled","This service exposes inventory only; execution is disabled.")
        ticket = body.get("request_id")
        if not isinstance(ticket, str) or not REQUEST.fullmatch(ticket):
            raise APIError(400, "invalid_selection", "Use a valid submission request ID.")
        try:
            request = self.launch_selection({key: value for key, value in body.items() if key != "request_id"})
            with (self.store.root / ".web-launch-submit.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                previous = self.ticket(ticket, self.store.records())
                if previous is not None:
                    if self.selection(previous["selection"]) != request:
                        raise APIError(409, "request_changed", "This submission already has a different selection.")
                    return self.status(ticket)
                guard = baselines.registry_lock(self.store) if request.get("comparison_baselines") else nullcontext()
                with guard:
                    self.enqueue(ticket, request)
        except APIError:
            raise
        except StoreError as exc:
            raise APIError(503, "store_unavailable", "The launcher could not verify the committed results store.") from exc
        except (OSError, ValueError) as exc:
            raise APIError(400, "invalid_launch", str(exc)) from exc
        for event in self.wake.values():
            event.set()
        return self.status(ticket)

    @staticmethod
    def selection(data):
        return {"machine": LOCAL, "preset": DEFAULT_PRESET, "optimization": "", "flags": [], **data}

    def enqueue(self, ticket, selection):
        machine, compiler, preset, optimization, flags = (
            selection[key] for key in ("machine", "compiler", "preset", "optimization", "flags"))
        labels, _, bindings = self.available()
        if (machine, compiler) not in labels:
            raise APIError(409, "compiler_unavailable", "Choose a compiler configured for the selected target machine.")
        compiler_label = labels[machine, compiler]
        if self.demo:
            if (preset != DEFAULT_PRESET or optimization or flags
                    or any((test, machine, compiler, preset) not in bindings for test in selection["tests"])):
                raise APIError(400, "invalid_demo_selection", "Choose a demo build and registered sample tests.")
            jobs = [{"target": "demo", "campaign": demo_launch.CAMPAIGN, "compiler": compiler_label,
                     "candidate": compiler == "demo-candidate", "tests": selection["tests"]}]
            self.write_ticket(ticket, selection, compiler_label, demo_launch.MACHINE["label"], jobs)
            return
        if machine == dtm_provider.TARGET:
            machine_label = dtm_provider.LABEL
        else:
            machine_label = LOCAL_LABEL if machine == LOCAL else self.h20.machines[machine]["label"]
        native, plans, remote = self.selected_plans(selection, bindings)
        # Snapshot every recipe and resolve aliases before publishing the durable ticket.
        jobs, objects = [], {}
        names = selection.get("comparison_baselines", [])
        registry = baselines.approval_records(self.store.records()) if names else None
        for packet, plan in self.prepare_native_plans(selection, native, plans, compiler_label):
            plan["launch_settings"].update(target_machine=machine_label, target_id=machine)
            pinned = pin_plan(self.store, packet, plan)
            campaign = native_dsl.CAMPAIGN if pinned["schema"] == native_dsl.PLAN else CAMPAIGN
            job = {"target": machine, "campaign": campaign, "plan_id": pinned["id"],
                   "tests": [test["id"] for test in plan["tests"]]}
            if names:
                job["compiler_baselines"] = baselines.bind(plan, packet, names, registry)
            jobs.append(job)
        for test in remote:
            job, captured = self.h20.queue_job(test, machine, compiler, optimization, flags)
            jobs.append(job)
            objects.update(captured)
        self.write_ticket(ticket, selection, compiler_label, machine_label, jobs, objects)

    def selected_plans(self, selection, bindings):
        machine, compiler, preset, optimization, flags = (
            selection[key] for key in ("machine", "compiler", "preset", "optimization", "flags"))
        native = defaultdict(set)
        plans, remote = {}, []
        pending = selection.get("binding")
        git_bindings = []
        for test in selection["tests"]:
            binding = bindings.get((test, machine, compiler, preset))
            if binding is None:
                raise APIError(409, "test_unavailable", f"{test} has no plan for this machine, compiler and options preset.")
            target, source, plan, editable = binding
            if plan and plan.get("git_source", {}).get("review"):
                git_bindings.append(enrollment_binding(test, machine, compiler, preset, plan))
            if (pending and plan and plan.get("adoption_generation")
                    and enrollment_binding(test, machine, compiler, preset, plan) == pending):
                pending = None
            status = self.binding_status(target, compiler)
            if status["state"] != "eligible":
                raise APIError(409, status["code"], status["message"])
            if (optimization or flags) and not editable:
                raise APIError(400, "options_unavailable", f"{test} uses fixed compiler options. Choose its preset defaults.")
            if target in self.queued_providers:
                remote.append(test)
            else:
                check_flags(flags)
                native[plan["id"]].add(test)
                plans[plan["id"]] = source, plan
        # One fixed-size digest covers every selected Git case even in a
        # mixed 40-case submission. Recheck before publishing any derived plan.
        digest = sha256("".join(sorted(git_bindings)).encode()) if git_bindings else None
        if pending or selection.get("git_bindings") != digest:
            raise APIError(409, "enrollment_changed", "The reviewed launch plan changed. Recheck the Add tests catalog.")
        return native, plans, remote

    def prepare_native_plans(self, selection, native, plans, compiler_label):
        for parent_id in sorted(plans):
            source, original = plans[parent_id]
            yield selected_native_plan(source, original, native[parent_id], compiler_label, selection["preset"],
                                       selection["optimization"], selection["flags"])

    def baseline_preview(self, body):
        try:
            selection = self.launch_selection(body)
            names = selection.get("comparison_baselines", [])
            if not names:
                return {"jobs": []}
            labels, _, bindings = self.available()
            label = labels.get((selection["machine"], selection["compiler"]))
            if label is None:
                raise APIError(409, "compiler_unavailable", "Choose a configured compiler.")
            native, plans, _ = self.selected_plans(selection, bindings)
            registry = baselines.approval_records(self.store.records())
            jobs = []
            for packet, plan in self.prepare_native_plans(selection, native, plans, label):
                references = baselines.bind(plan, packet, names, registry)
                jobs.append({"tests": [item["id"] for item in plan["tests"]], "references": references})
            return {"jobs": jobs}
        except StoreError as error:
            raise APIError(503, "store_unavailable", "The launcher could not verify the results store.") from error
        except APIError:
            raise
        except (OSError, ValueError) as error:
            raise APIError(400, "invalid_launch", str(error)) from error

    def write_ticket(self, ticket, selection, compiler_label, machine_label, jobs, objects=None):
        objects = objects or {}
        for index, job in enumerate(jobs, 1):
            run_key = f"web-{ticket}-{index}"
            job.update(run_key=run_key, run_id=identity("run", [job["campaign"], run_key]), machine=machine_label)
        key = TICKET + ticket
        submitted = datetime.now(timezone.utc).isoformat(timespec="seconds")
        data = {"jobs": jobs, "selection": selection, "submitted_at": submitted, "compiler_label": compiler_label}
        self.store.commit(key, [row("annotation", [key], data, sorted(objects))], objects)

    @staticmethod
    def ticket(ticket, records):
        return next((entry["data"] for entry in records
                     if entry["kind"] == "annotation" and entry["key"] == [TICKET + ticket]), None)

    @staticmethod
    def tickets(records):
        for entry in records:
            if entry["kind"] == "annotation" and entry["key"][0].startswith(TICKET):
                ticket = entry["key"][0].removeprefix(TICKET)
                if REQUEST.fullmatch(ticket):
                    yield ticket, entry["data"]

    @staticmethod
    def index(records):
        runs, attempts, errors, cancellation = {}, {}, {}, {}
        for entry in records:
            kind, key, data = (entry[field] for field in ("kind", "key", "data"))
            if kind == "run" and key[1].startswith("web-"):
                runs[identity("run", key)] = data
            elif kind == "attempt" and key[0] == H20_CAMPAIGN and key[1].startswith("web-"):
                attempts[key[1]] = data
            elif kind == "annotation" and key[0].startswith(TICKET + "error:"):
                errors[key[0].removeprefix(TICKET + "error:")] = data["message"]
            elif kind == "annotation":
                for prefix in (CANCEL_REQUEST, CANCELLED_BEFORE_REMOTE, NATIVE_CANCEL):
                    if key[0].startswith(prefix):
                        cancellation.setdefault(key[0].removeprefix(prefix), set()).add(prefix)
        return runs, attempts, errors, cancellation

    def job_status(self, job, index, result_prefix=""):
        runs, attempts, errors, cancellation = index
        run = runs.get(job["run_id"])
        error = errors.get(job["run_key"])
        state = run["state"] if run else "queued"
        attempt = attempts.get(job["run_key"], {})
        remote = attempt.get("remote_status", {})
        scheduler = remote.get("reservation", {})
        if state in ACTIVE and remote:
            if remote.get("connection") == "unknown":
                state = "unknown"
            elif scheduler.get("allocation") == "released" or scheduler.get("state") == "finishing":
                state = "collecting"
            elif scheduler:
                state = scheduler["state"] if scheduler["state"] in ACTIVE else "running"
        markers = cancellation.get(job["run_key"], ())
        if CANCELLED_BEFORE_REMOTE in markers or attempt.get("status") == "cancelled":
            state = "cancelled"
        elif markers and state in ACTIVE and state != "unknown":
            state = "cancelling"
        dtm = {}
        if job.get("target") == dtm_provider.TARGET:
            if self.dtm:
                dtm = self.dtm.status(job, state)
                state = dtm["state"]
                error = error or dtm["message"]
            elif state in ACTIVE:
                state = "unknown"
            if run and run["state"] == "incomplete" and CANCEL_REQUEST in markers and NATIVE_CANCEL in markers:
                state = "cancelled"
        if error and state != "unknown":
            state = "error"
        return {"run_key": job["run_key"], "run_id": job["run_id"], "tests": job["tests"],
                "target": job.get("target", "local"), "machine": job.get("machine", LOCAL_LABEL),
                "state": state, "error": error, "cancel_requested": bool(markers or scheduler.get("cancel_requested")),
                "slurm_job": (scheduler.get("slurm") or {}).get("job_id"), "observed": dtm.get("observed", scheduler.get("state")),
                **({"scheduler_job": dtm.get("scheduler_job")} if dtm else {}),
                "reservation_id": (run or {}).get("remote_plan", {}).get("reservation_id"),
                "submission_started": remote.get("submission_started", False),
                "allocation": scheduler.get("allocation"), "remote_ack": remote.get("remote_ack"),
                "connection": remote.get("connection"), "missing": remote.get("missing", []),
                "results": result_prefix + "/?run=" + job["run_id"] if run else None,
                "totals": run.get("totals") if run else None,
                **({"compiler_baselines": baselines.comparison_links(job),
                    "baseline_comparison": "/baseline-comparison?run=" + job["run_id"]}
                   if job.get("compiler_baselines") else {})}

    def status(self, ticket, records=None):
        records = self.store.records() if records is None else records
        data = self.ticket(ticket, records)
        if data is None:
            raise APIError(404, "launch_not_found", "This submission is unavailable.")
        if data.get("pruned"):
            raise APIError(410, "launch_pruned", "This submission was removed by results retention.")
        index = self.index(records)
        return {"id": ticket, "compiler": data.get("compiler_label", data["selection"]["compiler"]),
                "jobs": [self.job_status(job, index, self.result_prefix) for job in data["jobs"]]}

    def cancel_provider_ticket(self, ticket, target):
        if self.catalog_only:
            raise APIError(403, "submission_disabled", "This service exposes inventory only.")
        status = self.status(ticket)
        if not status["jobs"] or any(job["target"] != target for job in status["jobs"]):
            raise APIError(404, "provider_job_not_found", "This submission does not belong to this provider.")
        for job in status["jobs"]:
            if job["state"] not in ACTIVE:
                continue
            prefix = NATIVE_CANCEL if target == LOCAL else CANCEL_REQUEST
            key = prefix + job["run_key"]
            self.store.commit(key, [row("annotation", [key], {"cancel_requested": True})])
        self.wake[target].set()
        return self.status(ticket)

    def recent(self):
        records = self.store.records()
        index = self.index(records)
        tickets = list(self.tickets(records))
        return [{"id": ticket, "compiler": data.get("compiler_label", data["selection"]["compiler"]),
                 "submitted_at": data.get("submitted_at"), **self.job_status(job, index, self.result_prefix)}
                for ticket, data in reversed(tickets) for job in data["jobs"]]

    def run_job(self, job, index):
        if self.demo:
            if job["run_id"] not in index[0]:
                demo_launch.start(self.store, job)
            if not self.stop.wait(4):
                demo_launch.complete(self.store, job)
        elif job.get("target") == dtm_provider.TARGET:
            self.dtm.advance(job, CANCEL_REQUEST in index[3].get(job["run_key"], ()), index[0].get(job["run_id"]))
        elif job.get("target") in self.queued_providers:
            provider = self.queued_providers[job["target"]]
            markers = index[3].get(job["run_key"], ())
            attempt = index[1].get(job["run_key"], {})
            if CANCEL_REQUEST in markers and provider.cancel(job, attempt):
                key = CANCELLED_BEFORE_REMOTE + job["run_key"]
                self.store.commit(key, [row("annotation", [key], {"cancelled": True})])
            elif CANCEL_REQUEST not in markers:
                provider.advance(job, attempt)
        else:
            if job["run_id"] not in index[0]:
                prepare(self.store, job["plan_id"], job["run_key"])
            execute(self.store, job["run_key"])

    def work(self, kind):
        wake = self.wake[kind]
        with (self.store.root / (".web-launch-" + kind + ".lock")).open("a") as lock:
            while not self.stop.is_set():
                wake.clear()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    wake.wait(3)
                    continue
                try:
                    self.work_once(kind)
                except StoreError:
                    # A restored artifact can make the next queue scan usable.
                    pass
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                wake.wait(.4 if kind == dtm_provider.TARGET else POLL_SECONDS if kind in self.queued_providers else 3)

    def work_once(self, kind):
        records = self.store.records()
        index = self.index(records)
        for _, ticket in self.tickets(records):
            for job in ticket["jobs"]:
                if self.stop.is_set():
                    return
                if job.get("target", "local") != kind:
                    continue
                status = self.job_status(job, index)
                attempt = index[1].get(job["run_key"], {})
                needs_ack = attempt.get("remote_status", {}).get("remote_ack") == "pending"
                if kind != dtm_provider.TARGET and status["state"] not in ACTIVE and not (needs_ack and not status["error"]):
                    continue
                try:
                    self.run_job(job, index)
                except (OSError, ValueError) as exc:
                    if getattr(exc, "code", None) in {"native_controller_busy", "docker_disconnected"}:
                        continue
                    error = TICKET + "error:" + job["run_key"]
                    self.store.commit(error, [row("annotation", [error], {"message": str(exc)})])

    def probe_local(self, body):
        if self.catalog_only or self.demo:
            raise APIError(403, "submission_disabled", "Local Docker checks require live submission mode.")
        compiler = body.get("compiler")
        if set(body) != {"compiler"} or not isinstance(compiler, str) or (LOCAL, compiler) not in self.available()[0]:
            raise APIError(400, "unknown_profile", "Select a registered local worker image.")
        connection = check("connected", "docker_engine_replied", "Local Docker engine responded.")
        try:
            platform = next((plan["platform"] for (_, machine, image, _), (_, _, plan, _) in
                             self.available()[2].items() if machine == LOCAL and image == compiler and plan), PLATFORM)
            worker = DockerWorker(compiler, platform=platform) if platform != PLATFORM else DockerWorker(compiler)
        except ValueError as exc:
            raise APIError(400, "unknown_profile", str(exc)) from exc
        try:
            worker.verify_runtime()
        except WorkerError as exc:
            if exc.code in {"docker_unavailable", "docker_not_local"}:
                connection = check("unreachable", exc.code, str(exc))
                status = check("unchecked", "image_unchecked", "The pinned image could not be checked.")
            else:
                status = check("blocked", exc.code, str(exc))
        else:
            status = check("checked", "docker_image_verified",
                           "Pinned image and platform match. Compiler prerequisites are checked during launch.")
        observation = {"connection": connection, "status": status}
        self.docker_checks[compiler] = observation
        return observation

    def h20_replay_check(self, identifier, remote=None):
        inspection_only = remote is not None
        if self.demo and not inspection_only:
            raise APIError(404, "not_found", "No failed H20 attempt matches this ID.")
        if remote is None:
            remote = self.queued_providers[QUEUE].remote
        try:
            capture = remote.failed_replay(identifier)
        except StoreError as exc:
            raise APIError(503, "store_unavailable", "The original H20 attempt metadata could not be verified.") from exc
        if capture is None:
            raise APIError(404, "not_found", "No failed H20 attempt matches this ID.")
        attempt, plan = capture
        problems, settings = remote.replay_diagnostics(attempt, plan)
        if not inspection_only and not problems:
            try:
                self.store.records()
            except (OSError, StoreError):
                problems.append("Restore unavailable evidence before submitting from this read-only store")
        machine = None
        if inspection_only:
            problems.append("Open this results store as the primary store on a dashboard with live H20 submission")
        elif self.catalog_only or self.h20 is None:
            problems.append("Enable live submission with the original H20 target configured to replay this attempt")
        elif settings is not None:
            machine = self.h20.replay_machine(plan, settings)
            if machine is None:
                problems.append("The original Slurm profile, node, and CUDA toolchain must be approved in this dashboard")
        return remote, attempt, plan, machine, problems

    def h20_replay_status(self, identifier, remote=None):
        _, _, _, _, problems = self.h20_replay_check(identifier, remote)
        return {"ready": not problems, "problems": problems}

    def submit_h20_replay(self, identifier, body):
        ticket = body.get("request_id")
        if set(body) != {"request_id"} or not isinstance(ticket, str) or not REQUEST.fullmatch(ticket):
            raise APIError(400, "invalid_selection", "Supply only a replay request ID.")
        if self.demo or self.catalog_only or self.h20 is None:
            raise APIError(403, "submission_disabled", "Live H20 submission is disabled.")
        with (self.store.root / ".web-launch-submit.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            remote, attempt, plan, machine, problems = self.h20_replay_check(identifier)
            if problems:
                raise APIError(409, "h20_replay_blocked", ". ".join(problems))
            selection = {"replay_attempt": identifier, "compiler": plan.get("compiler", "Captured CUDA"),
                         "machine": machine[0], "tests": [attempt["key"][2]]}
            try:
                previous = self.ticket(ticket, self.store.records())
                if previous is not None:
                    if previous["selection"] != selection:
                        raise APIError(409, "request_changed", "This submission already has a different selection.")
                    return self.status(ticket)
                remote.replay(attempt["key"][1], f"web-{ticket}-1")
                job = {"target": QUEUE, "campaign": H20_CAMPAIGN, "tests": selection["tests"]}
                self.write_ticket(ticket, selection, selection["compiler"], machine[1], [job])
            except APIError:
                raise
            except (OSError, ValueError) as exc:
                raise APIError(409, "h20_replay_blocked", str(exc)) from exc
        self.wake[QUEUE].set()
        return self.status(ticket)

    def native_rerun(self, identifier, body=None):
        if self.demo or self.catalog_only:
            raise APIError(404, "not_found", "Selected-case reruns require an enabled local launcher.")
        records = self.store.records()
        attempt = next((row for row in reversed(records) if row["kind"] == "attempt"
                        and identity("attempt", row["key"]) == identifier), None)
        if (not attempt or attempt["data"].get("status") not in {"failed", "passed"}
                or not attempt["data"].get("native_plan_id")):
            raise APIError(404, "not_found", "No completed native attempt can be rerun from this store.")
        original = retained_plan(self.store, attempt["data"]["native_plan_id"], records)
        require_runnable(original)
        test_id = attempt["key"][2]
        test = next(test for test in original["tests"] if test["id"] == test_id)
        editable = can_override(test)
        body = {} if body is None else body
        action = body.get("action", "preview")
        ticket = body.get("request_id")
        optimization = body.get("optimization", "")
        if (set(body) - {"action", "optimization", "flags", "review", "request_id"}
                or action not in ("preview", "submit") or optimization not in LEVELS
                or (action == "submit" and (not isinstance(ticket, str) or not REQUEST.fullmatch(ticket)))):
            raise APIError(400, "invalid_rerun", "Choose valid compiler overrides and review the resulting recipe.")
        flag_text = body.get("flags", shlex.join(test.get("launch_flags", ())))
        try:
            flags = flags_from_text(flag_text)
            check_flags(flags)
            if not editable and (optimization or flags != test.get("launch_flags", [])):
                raise ValueError("This suite uses fixed compiler options.")
            settings = original.get("launch_settings", {})
            label = settings.get("compiler") or self.labels.get(original["image_id"], original["image_id"])
            preset = settings.get("options", {}).get("Preset", DEFAULT_PRESET)
            packet, plan = selected_native_plan(self.store, original, {test_id}, label, preset, optimization, flags)
            entries = archive_entries(packet, allow_links=True)
            recipe = build_recipe(plan["tests"][0], entries, native_only=original.get("options_reader") == NATIVE_OPTIONS)
        except (ResolutionError, ValueError) as exc:
            raise APIError(400, "invalid_rerun", str(exc)) from exc
        parent = identity("run", attempt["key"][:2])
        plan["rerun_origin"] = {"run": parent, "attempt": identifier}
        review = sha256(canonical(plan))
        preview = {"test": test_id, "parent": parent, "attempt": identifier, "compiler": label,
                   "image": original["image_id"], "editable": editable, "flags": flag_text, "review": review,
                   "baseline": attempt["data"].get("native_replay", {}).get("baseline_sha256"),
                   "phases": [{"name": phase["name"], "argv": phase["argv"]} for phase in recipe["phases"]]}
        if action == "preview":
            return preview
        if body.get("review") != review:
            raise APIError(409, "review_changed", "The rerun recipe changed. Preview it again.")
        selection = {"machine": LOCAL, "compiler": original["image_id"], "preset": preset,
                     "tests": [test_id], "optimization": optimization, "flags": flags,
                     "rerun_of_attempt": identifier, "review": review}
        with (self.store.root / ".web-launch-submit.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = self.ticket(ticket, self.store.records())
            if previous:
                if previous["selection"] != selection:
                    raise APIError(409, "request_changed", "This ticket already names another submission.")
            else:
                pinned = pin_plan(self.store, packet, plan)
                campaign = native_dsl.CAMPAIGN if pinned["schema"] == native_dsl.PLAN else CAMPAIGN
                job = {"target": LOCAL, "campaign": campaign, "plan_id": pinned["id"], "tests": [test_id]}
                self.write_ticket(ticket, selection, label, LOCAL_LABEL, [job])
        self.wake[LOCAL].set()
        return self.status(ticket)

    def resolve(self, path):
        rerun = re.fullmatch(r"/v1/attempts/([0-9a-f]{64})/native-rerun", path)
        if rerun:
            return Route(read=lambda: self.native_rerun(rerun[1]),
                         write=lambda body: self.native_rerun(rerun[1], body), json_body=True)
        match = re.fullmatch(r"/v1/attempts/([0-9a-f]{64})/h20-replay", path)
        if match:
            identifier = match[1]
            return Route(read=lambda: self.h20_replay_status(identifier),
                         write=lambda body: self.submit_h20_replay(identifier, body), json_body=True)
        if path == "/v1/test-launch/probe-dtm" and self.dtm and not self.catalog_only:
            def probe(body):
                if set(body) != {"compiler"} or not isinstance(body["compiler"], str):
                    raise APIError(400, "unknown_profile", "Choose a registered ARM64 dTM worker image.")
                return self.dtm.probe(body["compiler"], self)
            return Route(write=probe, json_body=True)
        if path == "/v1/test-launch/probe":
            return Route(write=self.probe_local, json_body=True)
        if path == "/v1/test-launch/catalog":
            return Route(read=self.catalog)
        if path == "/v1/test-launch/groups":
            return Route(read=self.groups, write=self.save_group, json_body=True)
        if path == "/v1/test-launch/baseline-preview":
            return Route(write=self.baseline_preview, json_body=True)
        if path == "/v1/test-launch/submissions":
            return Route(write=self.submit, json_body=True)
        match = re.fullmatch(r"/v1/test-launch/submissions/([0-9a-f]{32})", path)
        if match:
            return Route(read=lambda: self.status(match[1]))
        return None
