#!/usr/bin/env python3
"""Read stock option values and legacy option files using Python only."""

import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

HOME = Path("/opt/cti")
GROUPS = "/tmp/opencti/input/groups"
KEY = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
OS_NAME = platform.system()
OS_ARCH = platform.machine()
OS_RELEASE = platform.release()


def observable_name(name, known):
    if name in known or re.fullmatch(r"(?:Regression|Applications|ScriptSuites)_[A-Za-z_0-9]+", name):
        return True
    extra = re.fullmatch(r"EXTRA_(?:PRE_|POST_)([A-Za-z_0-9]+)", name)
    if extra and extra[1] in known:
        return True
    modified = re.fullmatch(r"([A-Za-z_0-9]+)_(?:X?QUALIFIERS|ITERATION_[0-9]+)", name)
    return bool(modified and modified[1] in known)


def customizable_options():
    path = HOME / "conf/TestLevelCustomizableOptions.conf"
    keys = set()
    for line in path.read_bytes().splitlines():
        if line.startswith(b"#"):
            continue
        key = line.partition(b"@")[0].decode("utf-8", "replace")
        if key in keys:
            raise ValueError(f"duplicate option definition: {key}")
        keys.add(key)
    return sorted(key for key in keys if KEY.fullmatch(key))


def load_options(path, environment, tempdir):
    """Evaluate an option file in a fresh shell, matching the legacy snapshot."""
    script = (
        '. "$1"; status=$?; [ "$status" -eq 0 ] || exit "$status"; '
        '[ -z "${TEST_WORK_DIR:-}" ] || export TEST_WORK_DIR; '
        '[ -z "${LOG:-}" ] || export LOG; '
        'exec env -0'
    )
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", script, "options", str(path)],
        env=environment, cwd=tempdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise ValueError(f"option loader for {path} exited with status {result.returncode}")
    values = {}
    for record in result.stdout.split(b"\0"):
        if not record:
            continue
        name, separator, value = record.partition(b"=")
        if not separator or not re.fullmatch(rb"\w+", name):
            raise ValueError(f"invalid environment record for {path}")
        values[name.decode()] = value.decode("utf-8", "surrogateescape")
    if not values:
        raise ValueError(f"option loader for {path} produced no environment")
    for keep in ("_", "CLEARCASE_ROOT", "PS1"):
        if keep in environment and keep != "_":
            values[keep] = environment[keep]
    result_env = values
    result_env["_"] = environment.get("_", result_env.get("_", ""))
    return result_env


def observed(environment, known):
    return {name: value for name, value in sorted(environment.items())
            if observable_name(name, known)}


def main():
    request = json.loads(Path("/cti-options/request.json").read_bytes())
    customizable = customizable_options()
    known = set(customizable) | set(request["global"]) | {
        "CTI_HOME", "CTI_GROUPS", "ERROR_OUTPUT_QUALIFIERS", "RUNTIME_OUTPUT_QUALIFIERS"}

    environment = dict(os.environ)
    environment["CTI_HOME"] = str(HOME)
    environment["CTI_TARGET_OS"] = OS_NAME
    environment["CTI_TARGET_ARCH"] = OS_ARCH
    environment["CTI_TARGET_OS_RELEASE"] = OS_RELEASE
    environment = load_options(HOME / "conf/default.conf", environment, "/tmp")
    environment.setdefault("CTI_COMPILE_HOST_OS", environment["CTI_TARGET_OS"])
    environment.setdefault("DATA_MODE_CHECK", "true")
    environment["CTI_GROUPS"] = GROUPS
    layers = [["worker conf/default.conf", observed(environment, known)]]

    if request.get("mode") != "defaults":
        environment.update(request.get("early") or {})
        layers.append(["-px", observed(environment, known)])
        environment["USER_OPTIONS_FILE"] = "/tmp/opencti/input/run.opt"
        environment = load_options(Path(environment["USER_OPTIONS_FILE"]), environment, "/tmp")
        layers.append(["stock run.opt", observed(environment, known)])
        extra = Path("/tmp/opencti/input/extra.opt")
        if extra.is_file():
            environment = load_options(extra, environment, "/tmp")
            layers.append(["stock extra.opt", observed(environment, known)])
        environment.update(request.get("late") or {})
        environment["CTI_GROUPS"] = GROUPS
        layers.append(["-x", observed(environment, known)])

    # The oracle mode enumerates the stock suite in the legacy workflow. Native
    # plans no longer use that path; retain the empty catalog contract.
    catalog = {}
    print("OPENCTI_CATALOG " + json.dumps(
        {"customizable": customizable, "layers": layers, "catalog": catalog},
        sort_keys=True, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
