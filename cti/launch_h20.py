"""Load site-owned H20 test recipes and pin a web submission to the existing gateway."""

import json
from pathlib import Path
import re

from .adoption import private_json
from .backends.h20_worker import logical
from .remote_gpu import absolute, make_packet
from .store import canonical, sha256
from tools.cti_reservation.protocol import NAME

SCHEMA = "opencti.h20-launch/v1"
COMPILER = re.compile(r"(?:sha256:[a-f0-9]{64}|[A-Za-z0-9][A-Za-z0-9_.-]{0,63})")
SSH_NAME = r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*"
SSH = re.compile(rf"(?:{SSH_NAME}|ssh://{SSH_NAME}(?::([0-9]{{1,5}}))?)")


def valid_host(host):
    match = SSH.fullmatch(host) if isinstance(host, str) and len(host) <= 255 else None
    return match and (not match[1] or 1 <= int(match[1]) <= 65535)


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
            fields(case, ("source", "entry", "inputs", "targets"), ("argv", "artifacts", "allow_overrides"))
            logical(test)
            if len(test.split("/")) < 3 or not test.startswith(("CUDA/", "H20/")):
                raise ValueError("H20 test IDs must start with CUDA/ or H20/ and include a unit and case.")
            inputs = [logical(item) for item in array(case["inputs"], 128, "inputs")]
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
                                "inputs": inputs, "artifacts": artifacts, "argv": argv,
                                "group": test.rsplit("/", 1)[0]}
        self.default_machine = config.get("default_machine")
        if self.default_machine is not None and (not isinstance(self.default_machine, str)
                or not any(self.default_machine in test["targets"] for test in self.tests.values())):
            raise ValueError("The default H20 machine must have at least one registered test.")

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

    def packet(self, test, machine, compiler, optimization, flags):
        case = self.tests[test]
        spec = self.machines[machine]
        toolchain = spec["toolchains"][compiler]
        options = (["-O" + optimization] if optimization else []) + flags
        raw = make_packet(case["source"], case["inputs"], case["entry"], case["argv"], case["artifacts"],
                          toolchain["nvcc"], compiler_flags=options, expected_node=spec["node"])
        comparable = json.loads(raw)
        del comparable["settings"]["nvcc"]
        scope = sha256(canonical([comparable, spec["host"], spec["profile"]]))
        route = {key: spec[key] for key in ("host", "profile", "staging", "minutes")}
        route.update(test=test, group=case["group"], compiler=toolchain["label"], machine=spec["label"], machine_id=machine,
                     options={"Optimization": "-O" + optimization if optimization else "Launcher default",
                              "Compiler flags": " ".join(flags)}, comparison=scope)
        return raw, route
