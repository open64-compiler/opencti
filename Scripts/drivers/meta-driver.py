#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Based on the Classic meta-driver, copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Run a trusted Classic site unit with a Python driver and literal options."""

import argparse
import errno
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

VARIABLE = re.compile(r"\$\{(CTI_GROUPS|CTI_HOME)\}|\$(CTI_GROUPS|CTI_HOME)\b")


class Cancelled(Exception):
    """The dTM parent has signalled this unit's process group."""


def invoke(command, env):
    work = Path(env["SAVED_TEST_WORK_DIR"])
    marker = work / "TMmsgs" / f"dtm_cancel.{env['DTM_TASK_ID']}"
    if cancelled or os.path.lexists(marker):
        raise Cancelled
    code = subprocess.run(command, cwd=env["TEST_WORK_DIR"], env=env).returncode
    if cancelled or os.path.lexists(marker):
        raise Cancelled
    return code


def directory(root, relative, *, fresh=False):
    """Create descendants one at a time. Never merge a run into a saved unit."""
    path = root
    parts = Path(relative).parts
    for i, name in enumerate(parts):
        path /= name
        if path.is_symlink():
            raise ValueError(f"Linked workspace component: {path}")
        path.mkdir(exist_ok=not fresh or i != len(parts) - 1)
    return path


def scratch_root(env):
    value = env.get("DTM_WORKDIR")
    if not value and env.get("DTM_CONF"):
        config = ElementTree.parse(env["DTM_CONF"]).getroot()
        host = socket.gethostname()
        machine = next((m for m in config.findall("machine") if m.findtext("host") == host), None)
        value = (machine.findtext("workdir") if machine is not None else None) or config.findtext("server/defworkdir")
    root = Path(value or "/tmp/dTM")
    if not root.is_absolute() or root.is_symlink():
        raise ValueError("Expected an absolute, unlinked dTM scratch directory")
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="tm.work.", dir=root))


def settings(env, unit):
    """Resolve only the unit-level, literal subset. Never source a site's configuration."""
    allowed = {"UNIT_DRIVER", "PRE_RUN_HOOKS", "POST_RUN_HOOKS", "TEST_AUXMODDIR",
               "TEST_AUXMODFILES", "DATA_MODE", "DATA_MODE_MAPPING"}
    registry = Path(env["CTI_HOME"]) / "conf/TestLevelCustomizableOptions.conf"
    if registry.is_file():
        allowed.update(line.partition("@")[0] for line in registry.read_text().splitlines() if "@" in line)
    extras = {f"EXTRA_{side}_{key}" for side in ("PRE", "POST") for key in ("PRE_RUN_HOOKS", "POST_RUN_HOOKS")}
    options = env.copy()
    path = Path(env["CTI_GROUPS"])
    prefix = ""
    for part in unit.split("/"):
        path /= part
        prefix += re.sub("[^A-Za-z0-9_]", "_", part) + "_"
        config = path / "tmconfig"
        values = {}
        if config.is_symlink():
            raise ValueError(f"Linked configuration: {config}")
        if config.exists():
            for number, line in enumerate(config.read_text().splitlines(), 1):
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                key, separator, value = line.partition("=")
                key, value = key.strip(), value.strip()
                if not separator or key not in allowed | extras:
                    raise ValueError(f"Unsupported unit setting at {config}:{number}")
                if value.startswith('"') and value.endswith('"') and len(value) >= 2:
                    value = value[1:-1]
                if any(c in value for c in '"`\0') or "$" in VARIABLE.sub("", value):
                    raise ValueError(f"Expected a literal setting at {config}:{number}")
                values[key] = VARIABLE.sub(lambda m: env[m[1] or m[2]], value)
        for layer in (values, {k: env[prefix + k] for k in allowed | extras if prefix + k in env}):
            for key, value in layer.items():
                if key in extras:
                    old = options.get(key, "")
                    value = (value + " " + old if key.startswith("EXTRA_PRE_") else old + " " + value).strip()
                options[key] = value
    for key in ("PRE_RUN_HOOKS", "POST_RUN_HOOKS"):
        options[key] = " ".join(options.get(p + key, "") for p in ("EXTRA_PRE_", "", "EXTRA_POST_")).strip()
    mode = options.get("DATA_MODE", "")
    options["DATA_MODE_FLAG"] = mode
    for mapping in options.get("DATA_MODE_MAPPING", "").split():
        selector, sep, flag = mapping.partition("/")
        if not sep or not selector:
            raise ValueError("Invalid DATA_MODE_MAPPING")
        if mode == selector:
            options["DATA_MODE_FLAG"] = flag
            break
    return options


def installed(env, folder, name):
    root = Path(env["CTI_HOME"]) / "Scripts" / folder
    # A stock name in an old packet is a configuration alias, never a program.
    if folder == "drivers" and name in ("regression.pl", "application.pl", "script-driver.pl"):
        name = name[:-3] + ".py"
    path = root / name
    if (not name or not root.is_absolute() or Path(name).is_absolute() or ".." in Path(name).parts
            or path.is_symlink() or path.resolve() != root.resolve() / name
            or not path.is_file() or not os.access(path, os.X_OK)):
        raise ValueError(f"cannot access or execute installed {folder} entry {name!r}")
    with path.open("rb") as script:
        header = script.readline(512).lower()
    if path.suffix.lower() in (".pl", ".pm") or (header.startswith(b"#!") and b"perl" in header):
        raise ValueError(f"Unsupported legacy entry {name!r}; provide a Python driver")
    return path


def diagnostic(result, suffix, message):
    print(message, file=sys.stderr, flush=True)
    path = Path(str(result) + suffix)
    if result.parent.is_symlink():
        raise ValueError("Linked messages directory")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "w") as out:
        if os.fstat(fd).st_nlink != 1 or not path.is_file():
            raise ValueError(f"Unsafe diagnostic: {path}")
        print(message, file=out)


def hooks(phase, unit, task, env, result):
    key = phase.upper() + "_RUN_HOOKS"
    names = env[key].split()
    if phase == "Pre" and env.get("TEST_AUXMODDIR"):
        names.insert(0, "buildAuxiliaryModules.py")
    report = result.parent / f"run.{task}.{phase}"
    failed = False
    for name in names:
        try:
            if (report.parent.is_symlink() or report.is_symlink()
                    or report.exists() and (not report.is_file() or report.stat().st_nlink != 1)):
                raise ValueError("Unsafe hook report")
            hook = installed(env, "utils", name)
            work = Path(env["TEST_WORK_DIR"])
            code = invoke([hook, unit, work / unit, report], env)
            if not code:
                continue
            reason = f"terminated by signal {-code}" if code < 0 else f"exited with status {code}"
        except (OSError, ValueError) as error:
            reason = str(error)
        diagnostic(result, ".Warnings", f"{key} hook {name}: {reason}")
        failed = True
    return failed


def run(unit, task, env, result, enumeration):
    try:
        options = settings(env, unit)
        driver = installed(env, "drivers", options.get("UNIT_DRIVER", ""))
        if not enumeration and hooks("Pre", unit, task, options, result):
            with result.open("x") as out:
                print(f"UNIT {unit} PreRunHookError", file=out)
            return 0
        code = invoke([driver, "-unit", unit], env)
        if code and not (code == 17 and not result.is_symlink() and result.is_file()):
            raise ValueError(f"{driver.name} returned {code}")
        if not enumeration:
            hooks("Post", unit, task, options, result)
        return code
    except (OSError, ValueError) as error:
        diagnostic(result, ".Errors", str(error))
        if not result.exists():
            with result.open("x") as out:
                print(f"UNIT {unit} DriverInternalError", file=out)
        return 17


def copy_file(item, target):
    """Publish only a complete file, keeping an existing name untouched."""
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".cti-copy-", delete=False) as tmp:
        try:
            with item.open("rb") as reader:
                shutil.copyfileobj(reader, tmp)
            tmp.flush()
            os.fchmod(tmp.fileno(), item.stat().st_mode & 0o777)
            tmp.close()
            os.link(tmp.name, target)
        finally:
            os.unlink(tmp.name)


def transfer(src, dest):
    """Create each destination exclusively, including hidden files and relative links."""
    if src.is_symlink() or not src.is_dir() or dest.is_symlink() or not dest.is_dir():
        raise ValueError(f"Unsafe collection directory: {src} or {dest}")
    for item in src.iterdir():
        target = dest / item.name
        if item.is_symlink():
            target.symlink_to(os.readlink(item))
        elif item.is_dir():
            target.mkdir()
            transfer(item, target)
        elif item.is_file():
            copy_file(item, target)
        else:
            raise ValueError(f"Unsupported scratch entry: {item}")


def execute(unit, task, env):
    if (not re.fullmatch(r"[1-9][0-9]*", task) or any(part in ("", ".", "..") for part in unit.split("/"))
            or re.search(r"[\s%]", unit) or unit.split("/")[0] == "TMmsgs"):
        raise ValueError("Expected a relative unit name and positive task ID")
    saved = Path(env["TEST_WORK_DIR"])
    source = Path(env["CTI_GROUPS"]) / unit / "Src"
    if not saved.is_absolute() or saved.is_symlink() or not source.is_absolute() or not source.is_dir():
        raise ValueError("Expected a real campaign directory and a unit Src directory")
    messages = directory(saved, "TMmsgs")
    enumeration = bool(env.get("CTI_ENUMFILE"))
    slots = [f"result.{task}", f"result.{task}.Warnings", f"result.{task}.Errors",
             f"run.{task}.Pre", f"run.{task}.Post"]
    if any(os.path.lexists(messages / slot) for slot in slots):
        raise ValueError("Use a fresh task directory to preserve previously collected evidence")
    if os.path.lexists(messages / f"dtm_cancel.{task}"):
        return 0
    if enumeration:
        marker = messages / f"enumfile.{task}"
        marker.touch(exist_ok=False)
        env["CTI_ENUMFILE"] = str(marker)
    else:
        directory(saved, unit, fresh=True)
    real = enumeration or env.get("DTM_USE_REAL_WORKDIR", "").lower() in ("yes", "true")
    root = saved if real else scratch_root(env)
    if not real:
        print(f"dTM worker scratch: {root}", file=sys.stderr, flush=True)
        directory(root, unit, fresh=True)
    result = directory(root, "TMmsgs") / f"result.{task}"
    env.update(UNITSRCPATH=str(source), CTI_MSGS_FILE=str(result), DTM_TASK_ID=task,
               TEST_WORK_DIR=str(root), SAVED_TEST_WORK_DIR=str(saved))
    try:
        status = run(unit, task, env, result, enumeration)
    except Cancelled:
        status = 5
    except (OSError, ValueError):
        if not real:
            print(f"retained worker scratch after driver error: {root}", file=sys.stderr)
        raise
    if real:
        return status

    # Keep importing the messages if artifact transfer fails, and publish the
    # final result last so readers never see a complete but uncollected unit.
    error = None
    try:
        if ((root / unit).resolve() != root.resolve() / unit or
                (saved / unit).resolve() != saved.resolve() / unit):
            raise ValueError("Linked unit collection directory")
        if os.path.lexists(root / unit):  # Some drivers clean up on success.
            transfer(root / unit, saved / unit)
    except (OSError, ValueError, RuntimeError) as exc:
        error = exc
        print(f"Collection failed for {unit}: {exc}", file=sys.stderr)
    try:
        if messages.is_symlink() or result.parent.is_symlink():
            raise ValueError("Linked messages directory")
        for item in result.parent.iterdir():
            if item.name not in slots or item.is_symlink() or not item.is_file():
                raise ValueError(f"Unexpected scratch message: {item}")
            if item != result:
                copy_file(item, messages / item.name)
        if not error and result.exists():
            copy_file(result, messages / result.name)
    except (OSError, ValueError) as exc:
        error = exc
        print(f"Collection failed for TMmsgs: {exc}", file=sys.stderr)
    if error:
        print(f"retained worker scratch after incomplete collection: {root}", file=sys.stderr)
        if not messages.is_symlink() and not os.path.lexists(messages / result.name):
            tag = "CopyFailNoDisk" if getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT) else "CopyFailUnknown"
            with (messages / result.name).open("x") as out:
                print(f"UNIT {unit} {tag}", file=out)
            # Java must not retry a unit with a recorded terminal verdict.
            return 17
        return 3
    shutil.rmtree(root)
    return status


cancelled = False


def stop(_signum, _frame):
    # dtm_runUTM.py signals the complete process group. Allow this process to
    # finish collecting the driver's partial evidence before the kill deadline.
    global cancelled
    cancelled = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-unit", required=True)
    parser.add_argument("-uid", required=True)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, stop)
    try:
        return execute(args.unit, args.uid, os.environ.copy())
    except (KeyError, ValueError, OSError, ElementTree.ParseError) as exc:
        print(f"meta-driver.py: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
