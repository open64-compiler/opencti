#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Build a Classic unit's ordered auxiliary sources in its private workspace."""
import os
from pathlib import Path
import re
import subprocess
import sys


def build(unit, workspace, report):
    env = os.environ
    auxdir = env.get("TEST_AUXMODDIR", "")
    if not auxdir:
        return
    relative = Path(auxdir)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise ValueError(f"TEST_AUXMODDIR must name a directory under Src: {auxdir!r}")
    source = Path(os.path.abspath(Path(env.get("CTI_GROUPS", "")) / unit / "Src" / relative))
    try:
        entries = sorted(p.name for p in source.iterdir() if not p.name.startswith(".") and p.is_file())
    except OSError as error:
        raise ValueError(f"Cannot read auxiliary source directory {str(source)!r}: {error}") from error
    modules = env.get("TEST_AUXMODFILES", "").split() or entries
    builddir = Path(os.path.abspath(workspace))
    if not builddir.is_dir() or builddir.is_symlink():
        raise ValueError(f"Cannot access auxiliary unit workspace {str(builddir)!r}")
    for component in relative.parts:
        builddir /= component
        if builddir.is_symlink():
            raise ValueError(f"Cannot build through linked auxiliary workspace directory {str(builddir)!r}")
        builddir.mkdir(exist_ok=True)
    if report:
        with open(report, "ab"):
            pass
    mapping = {}
    for entry in env.get("EXT_TO_FE", "").split():
        match = re.fullmatch(r"(\w+):(\w+)", entry)
        if not match:
            raise ValueError(f"can't parse entry {entry} in EXT_TO_FE list")
        mapping.setdefault(*match.groups())
    mode = env.get("DATA_MODE_FLAG", "")
    optimization = env.get("CTI_OPT_SIGN", "") + "O" + env.get("OPT_LEVEL", "")
    for module in modules:
        if "/" in module or module in (".", ".."):
            raise ValueError(f"Expected an auxiliary source filename in {str(source)!r}, got {module!r}")
        original = source / module
        if not original.is_file():
            raise ValueError(f"Missing auxiliary source {str(original)!r}")
        name = re.fullmatch(r"(.*)\.(\w+)", module)
        driver = mapping.get(name[2] if name and name[1] else "", env.get("TEST_LANG", ""))
        if not driver:
            raise ValueError(f"no extension -> FE mapping for auxiliary file {module}")
        compiler = env.get(driver, "")
        if not compiler:
            raise ValueError(f"Missing compiler setting {driver!r} for {module!r}")
        stem = name[1] if name else module
        obj, diagnostics = stem + ".o", stem + ".err"
        if module in (obj, diagnostics):
            raise ValueError(f"Auxiliary source name conflicts with a build artifact: {module!r}")
        for output in (module, obj, diagnostics):
            path = builddir / output
            if path.exists() or path.is_symlink():
                raise ValueError(f"Auxiliary workspace entry already exists: {str(path)!r}")
        (builddir / module).symlink_to(original)
        # Classic compiler/options are whitespace-split shell variables. Filenames
        # remain single arguments and redirection cannot clobber existing evidence.
        command = 'set -C; exec $1 $2 $3 $4 "$5" -c > "$6" 2>&1'
        status = subprocess.run(["/bin/sh", "-c", command, "buildAuxiliaryModules",
                                 compiler, env.get(driver + "_OPTIONS", ""), mode,
                                 optimization, "./" + module, "./" + diagnostics], cwd=builddir).returncode
        if status:
            wait_status = status << 8 if status > 0 else -status
            raise ValueError(f"Auxiliary build for {module!r} failed (wait status {wait_status}). See {str(builddir / diagnostics)!r}")
        if not (builddir / obj).is_file():
            raise ValueError(f"Auxiliary build did not produce {str(builddir / obj)!r}")


def main():
    if len(sys.argv) != 4:
        sys.exit("buildAuxiliaryModules: expected unit, workspace and report")
    unit, workspace, report = sys.argv[1:]
    try:
        build(unit, workspace, report)
    except (OSError, ValueError) as error:
        message = f"# {sys.argv[0]}: fatal error while processing unit {unit}: {error}"
        print(message, file=sys.stderr)
        if messages := os.environ.get("CTI_MSGS_FILE"):
            try:
                with open(messages + ".Errors", "a") as log:
                    print(message, file=log)
                Path(messages).write_text(f"UNIT {unit} DriverInternalError\n")
            except OSError as failure:
                print(f"CTI: cannot record hook error: {failure}", file=sys.stderr)
        return 17
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
