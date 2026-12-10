"""Load site-owned H20 test recipes and pin a web submission to the existing gateway."""

import json
from pathlib import Path
import re

from .adoption import private_json
from .backends.h20_worker import CUDA_FLAGS, LIMIT, PROFILE, logical
from .launch_options import DEFAULT_PRESET, check_flags
from .remote_gpu import CAMPAIGN, RemoteGpu, absolute, check_baseline_inputs, make_packet
from .ssh_hosts import valid_host
from .worker_checks import check
from .store import canonical, sha256
from tools.cti_reservation.protocol import NAME

QUEUE = "h20"
POLL_SECONDS = 5
SCHEMA = "opencti.h20-launch/v1"
COMPILER = re.compile(r"(?:sha256:[a-f0-9]{64}|[A-Za-z0-9][A-Za-z0-9_.-]{0,63})")


def fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError("Unexpected or missing H20 launch configuration fields.")


def array(value, maximum, name, *, required=True):
    if not isinstance(value, list) or not int(required) <= len(value) <= maximum or not all(isinstance(item, str) for item in value):
        raise ValueError(f"Use a bounded list for {name}.")
    return value


class H20Launch:
    def __init__(self, path):
        config = private_json(path, 256 * 1024)
        fields(config, ("schema", "machines", "tests"), ("default_machine",))
        if config["schema"] != SCHEMA:
            raise ValueError("Unsupported H20 launch configuration version.")
        if not isinstance(config["machines"], dict) or not 1 <= len(config["machines"]) <= 40:
            raise ValueError("Configure 1–40 H20 target machines.")
        self.machines = {machine: self.machine(machine, spec) for machine, spec in config["machines"].items()}
        self.tests = {}
        if not isinstance(config["tests"], dict) or not 1 <= len(config["tests"]) <= 200:
            raise ValueError("Configure 1–200 H20 test recipes.")
        for test, case in config["tests"].items():
            fields(case, ("source", "entry", "inputs", "targets"), ("argv", "artifacts", "allow_overrides", "baseline_inputs"))
            logical(test)
            if len(test.split("/")) < 3:
                raise ValueError("Test IDs must include a suite, unit and case.")
            inputs = [logical(item) for item in array(case["inputs"], 128, "inputs")]
            baselines = check_baseline_inputs(array(case.get("baseline_inputs", []), 128, "baseline inputs",
                                                    required=False), inputs)
            artifacts = [logical(item) for item in array(case.get("artifacts", []), 32, "artifacts", required=False)]
            argv = array(case.get("argv", []), 32, "argv", required=False)
            targets = case["targets"]
            if not isinstance(targets, dict) or not targets or targets.keys() - self.machines.keys():
                raise ValueError(f"{test} needs at least one configured target machine.")
            for machine, offered in targets.items():
                compilers = array(offered, 40, "compiler IDs")
                if not set(compilers) <= self.machines[machine]["toolchains"].keys() or len(set(compilers)) != len(compilers):
                    raise ValueError(f"{test} references an unknown or repeated H20 toolchain on {machine}.")
            if not isinstance(case["source"], str) or not Path(case["source"]).is_absolute():
                raise ValueError(f"{test} needs an absolute local source directory.")
            source = Path(case["source"]).resolve(strict=True)
            if not source.is_dir():
                raise ValueError(f"{test} source must be a directory.")
            editable = case.get("allow_overrides", True)
            if type(editable) is not bool:
                raise ValueError(f"{test} allow_overrides must be true or false.")
            self.tests[test] = {**case, "allow_overrides": editable, "source": source, "entry": logical(case["entry"]),
                                "inputs": inputs, "baseline_inputs": baselines, "artifacts": artifacts, "argv": argv,
                                "group": test.rsplit("/", 1)[0]}
        self.default_machine = config.get("default_machine")
        if self.default_machine is not None and (not isinstance(self.default_machine, str)
                or not any(self.default_machine in test["targets"] for test in self.tests.values())):
            raise ValueError("The default H20 machine must have at least one registered test.")

    def catalog(self):
        tests = {key: recipe["group"] for key, recipe in self.tests.items()}
        compilers, choices = {}, {}
        for test, recipe in self.tests.items():
            choices[test] = []
            for machine, toolchains in recipe["targets"].items():
                for compiler in toolchains:
                    compilers[machine, compiler] = self.machines[machine]["toolchains"][compiler]["label"]
                    choices[test].append({"machine": machine, "compiler": compiler,
                                          "preset": DEFAULT_PRESET, "editable": recipe["allow_overrides"]})
        return {
            "machines": [{"id": key, "label": site["label"], "platform": PROFILE["label"],
                          "flags_hint": "Examples include -lineinfo and --use_fast_math.",
                          "unavailable": "No Slurm recipe is registered for this test and selection.",
                          "status": check("deferred", "allocation_required",
                                          "Registered for queueing. GPU and CUDA checks run inside the Slurm allocation.")}
                         for key, site in self.machines.items()],
            "default_machine": self.default_machine,
            "tests": tests,
            "compilers": [{"machine": machine, "id": compiler, "label": label}
                          for (machine, compiler), label in compilers.items()],
            "choices": choices,
        }

    @staticmethod
    def machine(machine, spec):
        fields(spec, ("label", "host", "node", "profile", "staging", "minutes", "toolchains"))
        if (machine == "local" or not NAME.fullmatch(machine)
                or not isinstance(spec["label"], str) or not spec["label"].strip() or len(spec["label"]) > 100
                or not valid_host(spec["host"])
                or any(not isinstance(spec[key], str) or not NAME.fullmatch(spec[key]) for key in ("node", "profile"))
                or type(spec["minutes"]) is not int or not 1 <= spec["minutes"] <= 30
                or not isinstance(spec["staging"], str)):
            raise ValueError("Each H20 target needs an ID, label, SSH alias, Slurm node, profile, staging path and wall time.")
        absolute(spec["staging"])
        toolchains = spec["toolchains"]
        if not isinstance(toolchains, dict) or not 1 <= len(toolchains) <= 40:
            raise ValueError("Configure 1–40 CUDA toolchains per target machine.")
        for compiler, toolchain in toolchains.items():
            fields(toolchain, ("label", "nvcc"))
            if (not COMPILER.fullmatch(compiler) or not isinstance(toolchain["label"], str)
                    or not toolchain["label"].strip() or len(toolchain["label"]) > 100
                    or not isinstance(toolchain["nvcc"], str)):
                raise ValueError("Each H20 toolchain needs a compiler ID, label and absolute nvcc path.")
            absolute(toolchain["nvcc"])
        return spec

    def replay_machine(self, plan, settings):
        for machine, spec in self.machines.items():
            if (plan.get("machine_id", machine) == machine
                    and all(plan[field] == spec[field] for field in ("host", "profile", "staging"))
                    and plan["minutes"] <= spec["minutes"]
                    and settings.get("expected_node", spec["node"]) == spec["node"]
                    and any(settings.get("nvcc") == toolchain["nvcc"] for toolchain in spec["toolchains"].values())):
                return machine, spec["label"]
        return None

    def queue_job(self, test, machine, compiler, optimization, flags):
        check_flags(flags, CUDA_FLAGS.__contains__, "CUDA")
        raw, route = self.packet(test, machine, compiler, optimization, flags)
        digest = sha256(raw)
        return {"target": QUEUE, "campaign": CAMPAIGN, "packet": digest,
                "route": route, "tests": [test]}, {digest: raw}

    def packet(self, test, machine, compiler, optimization, flags):
        case = self.tests[test]
        spec = self.machines[machine]
        toolchain = spec["toolchains"][compiler]
        options = (["-O" + optimization] if optimization else []) + flags
        raw = make_packet(case["source"], case["inputs"], case["entry"], case["argv"], case["artifacts"],
                          toolchain["nvcc"], compiler_flags=options, expected_node=spec["node"],
                          baseline_inputs=case["baseline_inputs"])
        comparable = json.loads(raw)
        comparable.pop("replay", None)  # Capture metadata does not change the comparison scope.
        del comparable["settings"]["nvcc"]
        scope = sha256(canonical([comparable, spec["host"], spec["profile"]]))
        route = {key: spec[key] for key in ("host", "profile", "staging", "minutes")}
        route.update(test=test, group=case["group"], compiler=toolchain["label"], machine=spec["label"], machine_id=machine,
                     options={"Optimization": "-O" + optimization if optimization else "Launcher default",
                              "Compiler flags": " ".join(flags)}, comparison=scope)
        return raw, route


class H20Queue:
    """Execute previously pinned Slurm jobs even after a recipe is removed."""

    def __init__(self, store, remote=None):
        self.store = store
        self.remote = remote if remote is not None else RemoteGpu(store)

    def cancel(self, job, attempt):
        remote = attempt.get("remote_status", {})
        if not remote.get("submission_started") and not remote.get("reservation"):
            # The queue worker holds the same lock used to start the job.
            return True
        operation = "poll" if (remote.get("reservation") or {}).get("cancel_requested") else "cancel"
        self.remote.advance(job["run_key"], operation)
        return False

    def advance(self, job, attempt):
        run = job["run_key"]
        if not attempt:
            raw = self.store.read_object(job["packet"], LIMIT)
            self.remote.prepare(run, raw, job["route"])
        remote = attempt.get("remote_status", {})
        operation = "poll" if remote.get("submission_started") or remote.get("reservation") else "submit"
        self.remote.advance(run, operation)
