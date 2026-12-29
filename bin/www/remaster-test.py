#!/usr/bin/env python3
"""Remaster Classic test baselines with Python only."""

from __future__ import annotations

import argparse
from pathlib import Path
import os
import re
import sys
import tempfile

HOME = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HOME))

def log_header(text):
    header = {}
    for line in text.splitlines():
        if line.startswith(("# END OF HEADER", "# http://", "http://", "# https://", "https://")):
            break
        match = re.match(r"^(?:# )?(\S+?)\s*-->\s*(.*)$", line)
        if match:
            header[match[1]] = match[2].rstrip()
    return header


def classic_environment(root):
    env = dict(os.environ)
    try:
        lines = (root / "lib/CTI_global.env").read_text(encoding="latin-1").splitlines()
    except OSError:
        return env
    for line in lines:
        if line.lstrip().startswith("#") or not line.strip():
            continue
        key, separator, value = line.partition("=")
        if separator and key not in env:
            value = value.replace('"', "")
            env[key] = re.sub(r"\$(?:\{(\w+)\}|(\w+))",
                              lambda match: env.get(match[1] or match[2], ""), value)
    if not env.get("CTI_HOME") or "{CONFIGURE_" in env["CTI_HOME"]:
        env["CTI_HOME"] = str(root)
    return env


def parse_env_file(path):
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not match:
            continue
        key, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def test_environment(work, subdir, bname):
    env = {}
    candidates = [work / "TMEnv", work / f"{bname}.env", work / subdir / f"{bname}.env"]
    for candidate in candidates:
        env.update(parse_env_file(candidate))
    return env


def resolve_master(source, master_option, groups):
    if master_option:
        return Path(master_option)
    candidate = Path(str(source) + ".master")
    if candidate.is_symlink():
        target = Path(os.readlink(candidate))
        if not target.is_absolute():
            target = (candidate.parent / target)
        if groups.resolve() in target.resolve().parents or target.resolve().is_relative_to(groups.resolve()):
            return target
    if candidate.exists() and candidate.is_file():
        try:
            resolved = candidate.resolve()
            if groups.resolve() in resolved.parents:
                return resolved
        except OSError:
            pass
    return groups / Path(source).parent.relative_to(Path(source).parents[0]).name if False else None


def target_master(source, test_name, master_option, groups):
    if master_option:
        return Path(master_option)
    candidate = Path(str(source) + ".master")
    if candidate.is_symlink():
        target = Path(os.readlink(candidate))
        if not target.is_absolute():
            target = (candidate.parent / target)
        target = target.resolve() if target.exists() else target
        try:
            if target.resolve().is_relative_to(groups.resolve()):
                return target
        except OSError:
            pass
    if candidate.exists() and candidate.is_file():
        try:
            resolved = candidate.resolve()
            if resolved.is_relative_to(groups.resolve()):
                return resolved
        except OSError:
            pass
    relative = Path(test_name).parent
    if relative == Path("."):
        relative = Path("")
    return groups / relative / "Masters" / Path(source).name


def publish_copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    data = Path(source).read_bytes()
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".cti-remaster-", delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        name = tmp.name
    try:
        if Path(target).exists():
            try:
                os.chmod(name, Path(target).stat().st_mode & 0o777)
            except OSError:
                pass
        os.replace(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def usage(message=""):
    if message:
        print(message)
    print("usage: remaster-test.py -type err[,out] -dir d_name -scm RCS|SVN|ClearCase "
          "-cti_groups path test1 [test2 ...] | -log log_file")
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-view", "--view", default="")
    parser.add_argument("-dir", "--dir", dest="directory")
    parser.add_argument("-master", "--master")
    parser.add_argument("-user", "--user", default="")
    parser.add_argument("-comment", "--comment", default="")
    parser.add_argument("-type", "--type", dest="kind")
    parser.add_argument("-log", "--log")
    parser.add_argument("-scm", "--scm")
    parser.add_argument("-cti_groups", "--cti-groups", dest="cti_groups")
    parser.add_argument("-trace", "--trace", action="store_true")
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("tests", nargs="*")
    try:
        args, unknown = parser.parse_known_args(argv)
    except SystemExit:
        return usage()
    if unknown:
        return usage("Incorrect command line option(s) !")
    if args.help:
        return usage()
    if args.log:
        try:
            header = log_header(Path(args.log).read_text(encoding="latin-1", errors="replace"))
        except OSError as exc:
            return usage(f"Cannot read log file {args.log}: {exc}")
        args.view = header.get("VIEW", args.view)
        args.directory = header.get("TEST_WORK_DIR", args.directory)
        if header.get("TESTS"):
            args.tests = header["TESTS"].split()
        if not args.kind:
            args.kind = "err,out"
        args.cti_groups = header.get("CTI_GROUPS", args.cti_groups)
    if args.kind not in {"err", "out", "err,out", "out,err"}:
        return usage("ERROR: Mandatory -type option requires err and/or out argument; exiting ...\n")
    scm = args.scm or ""
    if scm.lower() not in {"rcs", "svn", "clearcase"}:
        return usage("Specify a valid software configuration management tool: 'ClearCase', 'RCS' or 'SVN' !")
    if not args.directory or not args.tests:
        return usage()
    if args.master:
        args.tests = args.tests[:1]
    if scm.lower() == "clearcase" and not args.view:
        return usage("For ClearCase a view has to be specified !")
    environment = classic_environment(HOME)
    groups_value = args.cti_groups or os.environ.get("CTI_GROUPS") or environment.get("CTI_GROUPS")
    if not groups_value:
        return usage("Specify the CTI_GROUPS path")
    groups = Path(groups_value)
    work = Path(args.directory)
    user = args.user or environment.get("CTI_USER", os.environ.get("USER", ""))
    comment = args.comment
    if comment and "/" in comment and Path(comment).exists() and Path(comment).is_file():
        comment = Path(comment).read_text(encoding="utf-8", errors="replace")
    if not comment:
        comment = f"Automatically remastered/created by {Path(__file__).name} [initiated by: {user}] - "
    modified = 0
    total = 0
    for test in args.tests:
        test_path = Path(test)
        base_name = test_path.name.rsplit(".", 1)[0] if "." in test_path.name else test_path.name
        subdir = test_path.parent
        test_env = test_environment(work, subdir, base_name)
        for item in args.kind.split(","):
            kind = item.strip()
            suffix_key = "ERROR_MASTER_SUFFIX" if kind == "err" else "OUTPUT_MASTER_SUFFIX"
            suffix = test_env.get(suffix_key, kind)
            source = work / subdir / f"{base_name}.{suffix}"
            if not source.exists():
                print(f"\nWarning: No source for re-master: {source} is missing from work area !")
                continue
            master = target_master(source, test, args.master, groups)
            total += 1
            if master.is_file() and master.read_bytes() == source.read_bytes():
                continue
            try:
                publish_copy(source, master)
            except OSError as exc:
                print(f"Cannot remaster {source} -> {master}: {exc}", file=sys.stderr)
                return 1
            modified += 1
            print(f"Remastered {master} from {source}")
    if modified == 0 and total == 0:
        print("No matching source files were found for this test.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
