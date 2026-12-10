"""Resolve explicit Open64 DSL phases for the bounded local Docker backend."""

import json
import re
import uuid

from .regression_catalog import fail, path_name
from ..api import unique_keys
from ..backends.docker import DockerWorker, LIMITS, PLATFORM, WorkerError
from ..snapshots import file_bytes
from ..store import sha256

MANIFEST = "dsl.json"
SPEC = "opencti.open64-dsl/v1"
PLAN = "opencti.native-dsl-plan/v1"
CAMPAIGN = "native-open64-dsl"
TOOL_ROOT = "/build/osprey/targdir"
DEPENDENCIES = "/opencti-dsl-dependencies"
PHASES = ("frontend", "lower", "inspect-ir", "codegen", "compile", "run", "compare")
COMPILER_PHASES = {"frontend", "lower", "codegen", "compile"}
TOOLS = {
    "openpy": TOOL_ROOT + "/driver/openpy",
    "torch2whirl": TOOL_ROOT + "/torch2whirl/torch2whirl",
    "be": TOOL_ROOT + "/be/be",
    "tensor_kernel_lower": TOOL_ROOT + "/ir_tools/tensor_kernel_lower",
    "ir_b2a": TOOL_ROOT + "/ir_tools/ir_b2a",
    "whirl2c": TOOL_ROOT + "/whirl2c/whirl2c",
    "cc": "/usr/bin/gcc",
    "python3": "/usr/bin/python3",
}
PROFILE_PHASES = {
    PLATFORM: frozenset(PHASES),
    "linux/arm64": frozenset(PHASES),
    "cuda/sm_90": frozenset(PHASES) - {"compile", "run"},
}
FAILURES = {
    "frontend": "CompileErr", "lower": "CompileErr", "inspect-ir": "IRCheckFailed",
    "codegen": "CompileErr", "compile": "CompileErr", "run": "ExecErr", "compare": "CompareInternalError",
}
DSL_LIMITS = {**LIMITS, "memory_mib": 2048, "timeout_seconds": 150, "tmpfs_mib": 128}
ENVIRONMENT = {
    "LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONPATH": f"/pytorch:{TOOL_ROOT}/torch2whirl/python:/src/osprey/torch2whirl/python",
    "LD_LIBRARY_PATH": ":".join(f"{TOOL_ROOT}/{part}" for part in ("be", "wopt", "lno", "ipl", "whirl2c", "cg")),
    "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
}
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def worker_for(image, profile=None):
    return DockerWorker(image, limits=DSL_LIMITS if profile is None else profile,
                        platform=PLATFORM if profile is None else profile.get("platform", PLATFORM))


def check_worker(worker, paths):
    worker.verify_runtime()
    argv = ["/bin/sh", "-ec",
            'for tool do if ! test -x "$tool"; then printf "%s\\n" "$tool"; exit 1; fi; done',
            "dsl-toolchain", "/usr/bin/python3", *paths]
    code, raw, state = worker.run(uuid.uuid4().hex, "dsl-probe", argv, [], timeout=12)
    if state != "exited" or code:
        missing = raw.decode(errors="replace").strip()
        raise WorkerError("dsl_prerequisite", "The pinned worker is missing a DSL tool" + (f": {missing}" if missing else ""))


def shape(value, required, optional=()):
    if not isinstance(value, dict) or not required <= value.keys() <= required | set(optional):
        fail("invalid_dsl_manifest", "Unexpected or missing manifest fields")


def title(value):
    if not isinstance(value, str) or not IDENTITY.fullmatch(value):
        fail("invalid_dsl_manifest", "Expected a bounded DSL case or unit name")
    return value


def names(values, limit=64):
    if not isinstance(values, list) or len(values) > limit:
        fail("invalid_dsl_manifest", "Expected a bounded path list")
    unique = list(dict.fromkeys(path_name(value) for value in values))
    if len(unique) != len(values):
        fail("invalid_dsl_manifest", "The manifest repeats a path")
    return unique


def translate(step, tools, entries):
    if (not isinstance(step, list) or not step or len(step) > 64
            or any(not isinstance(arg, str) or not arg or len(arg) > 2048
                   or any(char in arg for char in "\0\n\r") for arg in step)):
        fail("invalid_dsl_command", "Use an explicit, bounded argument vector")
    if step[0] not in TOOLS:
        fail("invalid_dsl_command", f"Unsupported DSL tool {step[0]!r}")
    tools.add(TOOLS[step[0]])
    resolved = [TOOLS[step[0]]]
    for arg in step[1:]:
        if arg.startswith("@dependency:"):
            relative = path_name(arg.removeprefix("@dependency:"))
            file_bytes(entries, "dependencies/" + relative)
            arg = f"{DEPENDENCIES}/{relative}"
        resolved.append(arg)
    return resolved


def diagnostic(value):
    shape(value, {"stderr_contains"}, ("exit_code",))
    phrase = value["stderr_contains"]
    code = value.get("exit_code")
    if (not isinstance(phrase, str) or not phrase or len(phrase) > 512
            or any(char in phrase for char in "\0\r\n")
            or (code is not None and (type(code) is not int or not 1 <= code <= 127))):
        fail("invalid_dsl_manifest", "A diagnostic requires a literal message and optional nonzero exit code")
    return value


def resolve_case(entries, unit, case, default_timeout=30, phase_limit=60):
    shape(case, {"name", "target", "inputs", "phases"}, ("oracle",))
    name = title(case["name"])
    target = case["target"]
    if not isinstance(target, str) or target not in PROFILE_PHASES:
        fail("unsupported_dsl_target", "Use a supported local Linux CPU target or the CUDA sm_90 code-generation target")
    input_names = names(case["inputs"])
    if not input_names:
        fail("missing_dsl_input", "Declare the original source or binary WHIRL input")
    if any(path in {name + ".env", name + ".err", "opencti-replay.env"} or
           path.startswith(name + ".") and path.endswith(".sh") for path in input_names):
        fail("invalid_dsl_manifest", "An input path collides with a generated replay recipe")
    source = f"groups/DSL/{unit}/Src/{name}"
    paths = [[f"{source}/{relative}", relative] for relative in input_names]
    for path, _ in paths:
        file_bytes(entries, path)
    tools, produced, phases = set(), set(input_names), []
    specifications = case["phases"]
    if not isinstance(specifications, list) or not 1 <= len(specifications) <= len(PHASES):
        fail("invalid_dsl_manifest", "Declare a bounded sequence of DSL phases")
    for index, specification in enumerate(specifications):
        shape(specification, {"name", "commands"}, ("outputs", "timeout_seconds", "diagnostic"))
        phase = specification["name"]
        if phase not in PHASES or (phases and PHASES.index(phase) <= PHASES.index(phases[-1]["name"])):
            fail("invalid_dsl_manifest", "DSL phases must occur once and in pipeline order")
        if phase not in PROFILE_PHASES[target]:
            fail("remote_dsl_target", "CUDA execution requires a qualified remote worker")
        commands = specification["commands"]
        timeout = specification.get("timeout_seconds", default_timeout)
        if not isinstance(commands, list) or not 1 <= len(commands) <= 8 or type(timeout) is not int or not 1 <= timeout <= phase_limit:
            fail("invalid_dsl_manifest", f"Each phase needs 1–8 commands and a timeout of 1–{phase_limit} seconds")
        outputs = names(specification.get("outputs", []), 32)
        if any(any(path == prior or path.startswith(prior + "/") or prior.startswith(path + "/")
                   for prior in produced) or path in {name + ".env", name + ".err", "opencti-replay.env"}
               or path.startswith(name + ".") and path.endswith(".sh") for path in outputs):
            fail("invalid_dsl_manifest", "Phase outputs must be new paths owned by that phase")
        produced.update(outputs)
        mode = "exit_compare" if phase == "compare" else "checked"
        step = {"name": phase, "argv": [translate(argv, tools, entries) for argv in commands], "outputs": outputs,
                "timeout": timeout, "mode": mode, "failure": FAILURES[phase],
                "timeout_tag": "LongCompilation" if phase in COMPILER_PHASES else "LongExec",
                "compiler_phase": phase in COMPILER_PHASES}
        if "diagnostic" in specification:
            if not step["compiler_phase"] or len(commands) != 1 or index != len(specifications) - 1 or outputs:
                fail("invalid_dsl_manifest", "An expected diagnostic must be the final single compiler command")
            step.update(mode="diagnostic", diagnostic=diagnostic(specification["diagnostic"]))
        phases.append(step)
    if any(stage["name"] == "run" for stage in phases) and phases[-1]["name"] != "compare":
        fail("invalid_dsl_manifest", "A correctness run requires a comparison phase")
    oracle = []
    if "oracle" in case:
        if phases[-1]["name"] != "compare":
            fail("invalid_dsl_manifest", "An oracle requires a comparison phase")
        for relative in names(case["oracle"]):
            path = "dependencies/" + relative
            data = file_bytes(entries, path)
            oracle.append({"path": path, "sha256": sha256(data), "bytes": len(data)})
        if not oracle:
            fail("missing_dsl_oracle", "The declared oracle must contain retained comparison data")
    if any(stage["name"] == "run" for stage in phases) and not oracle:
        fail("missing_dsl_oracle", "A correctness run requires retained oracle data")
    work = f"DSL/{unit}/{name}"
    options = {key: {"value": value, "origin": MANIFEST} for key, value in
               (("language", "Open64 DSL"), ("target", target), ("backend", "local-docker"))}
    return {"id": work, "name": name, "unit": f"DSL/{unit}", "driver": "dsl", "options": options,
            "recipe": {"unit": work, "stem": name, "files": paths, "environment": ENVIRONMENT,
                       "phases": phases, "dsl": {"target": target, "oracle": oracle, "tools": sorted(tools),
                                            "scope": "runtime verification" if any(stage["name"] == "run" for stage in phases)
                                                     else "compiler and IR verification"}}}


def resolve(entries, *, default_timeout=30, phase_limit=60):
    try:
        manifest = json.loads(file_bytes(entries, MANIFEST), object_pairs_hook=unique_keys)
    except (UnicodeError, ValueError, RecursionError) as exc:
        fail("invalid_dsl_manifest", f"Invalid DSL JSON ({type(exc).__name__})")
    shape(manifest, {"schema", "unit", "cases"})
    if manifest["schema"] != SPEC:
        fail("invalid_dsl_manifest", f"Expected schema {SPEC}")
    unit, cases = title(manifest["unit"]), manifest["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 32:
        fail("invalid_dsl_manifest", "Declare 1–32 local DSL cases")
    tests = [resolve_case(entries, unit, case, default_timeout, phase_limit) for case in cases]
    if len({test["name"] for test in tests}) != len(tests):
        fail("invalid_dsl_manifest", "The manifest repeats a DSL test identity")
    return {"units": [f"DSL/{unit}"], "tests": tests}


def dsl_recipe(test, entries):
    return test["recipe"]
