"""Check tracked entry points, the retirement ledger and the native runtime."""

import argparse
import ast
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import os


ROOT = Path(__file__).resolve().parents[2]
LEDGER = Path(__file__).parent / "archive/manifest.json"
INTERPRETER = re.compile(rb"(?i)(?:^|[/\s])perl(?:[0-9.]+)?(?:\s|$)")
SUFFIXES = {".pl", ".pm", ".plx", ".perl"}
SHELL = re.compile(rb"""(?im)^\s*(?:exec\s+|command\s+|env\s+)?(?:/\S+/)?perl(?:[0-9.]+)?(?:\s|$)""")
DISPATCH = re.compile(r"^(?:/[^\s]+/)?perl[0-9.]*$", re.I)


# Check package installation commands, not removal steps or historical names.
INSTALL = re.compile(
    rb"\b(?:apk\s+add|(?:apt(?:-get)?|yum|dnf|microdnf)\s+(?:-[\w-]+\s+)*install)\s+([^;&|]+)", re.I
)
PACKAGE = re.compile(rb"(?:perl[0-9.]*(?:-.*)?|libperl.*|lib[\w.-]+-perl|shasum)(?:[=<>:~].*)?", re.I)
COMMAND = re.compile(rb"(?:^|[;&|])\s*(?:exec\s+|env\s+)?(?:/\S+/)?(?:perl[0-9.]*|shasum)(?:\s|$)", re.I)


def dockerfile(path):
    return "dockerfile" in path.name.lower().split(".")


def docker_violations(raw):
    lines = (line for line in raw.splitlines() if not line.lstrip().startswith(b"#"))
    for line in re.sub(rb"\\\s*\n", b" ", b"\n".join(lines)).splitlines():
        run = re.match(rb"\s*RUN\s+(.+)", line, re.I)
        if not run:
            continue
        for packages in INSTALL.findall(run[1]):
            for token in packages.split():
                if PACKAGE.fullmatch(token.strip(b"'\"")):
                    yield "interpreter package installation"
        if COMMAND.search(run[1]):
            yield "interpreter or checksum command"


def makefile(path):
    name = path.name.lower()
    return (name.split(".", 1)[0] in {"makefile", "gnumakefile", "bsdmakefile"}
            or path.suffix.lower() in {".mk", ".mak", ".am"})


# Match commands rather than bare .pl arguments, which can be configuration aliases.
MAKE_COMMAND = re.compile(
    rb"""(?:^|[;&|\x60]|[({]shell\s+|\b(?:do|then|else|exec|env|command|install|cp|ln)\s+)"""
    rb"""\s*[-+@]*['"]?(?:[^\s;|&'"]*/)?"""
    rb"""(?:perl[0-9.]*|shasum|[\w.-]+\.(?:pl|pm|plx|perl))(?=$|[\s;|&)'"\x60])"""
    rb"""|\$[({](?:perl[0-9.]*|shasum)[)}]|@perl@""", re.I
)


def make_violations(raw):
    # Join physical lines before checking loops and pipelines in template files.
    prefix = b"\t"
    for line in re.sub(rb"\\\r?\n", b" ", raw).splitlines():
        code = line.partition(b"#")[0]
        if code.startswith(prefix):
            recipe = code[1:]
        elif code.startswith(b".RECIPEPREFIX"):
            prefix = code.partition(b"=")[2].lstrip()[:1] or b"\t"
            continue
        elif b"$(shell" in code or b"${shell" in code:
            recipe = code
        elif b";" in code:
            recipe = code.partition(b";")[2]  # target: prerequisites ; command
        elif b"=" in code:
            recipe = code.partition(b"=")[2]  # interpreter assigned to a tool variable
        else:
            continue
        if MAKE_COMMAND.search(recipe):
            yield "interpreter or retired tool in Makefile"


def violations(path, raw):
    if path.suffix.lower() in SUFFIXES:
        yield "retired script or module"
    if dockerfile(path):
        yield from docker_violations(raw)
    if makefile(path):
        yield from make_violations(raw)
    first = raw.partition(b"\n")[0]
    if first.startswith(b"#!") and INTERPRETER.search(first):
        yield "interpreter directive"
    if b"\0" in raw:
        return
    if path.suffix.lower() in {".py", ".cgi", ".sh", ".ksh", ".bash", ".php", ".java"} or first.startswith(b"#!"):
        if SHELL.search(raw):
            yield "interpreter command"
    if path.suffix == ".py" or (first.startswith(b"#!") and b"python" in first):
        tree = ast.parse(raw, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("retired_perl"):
                yield "retired interpreter oracle"
            if not isinstance(node, ast.Call) or not node.args:
                continue
            target = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if target not in {"run", "call", "Popen", "check_call", "check_output", "system",
                              "execv", "execvp", "execve", "execvpe", "invoke", "command"}:
                continue
            head = node.args[0]
            if isinstance(head, (ast.List, ast.Tuple)) and head.elts:
                head = head.elts[0]
            if isinstance(head, ast.Constant) and isinstance(head.value, str):
                if DISPATCH.fullmatch(head.value.split(" ", 1)[0]):
                    yield f"interpreter command at line {node.lineno}"


def checkout():
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
    ledger = json.loads(LEDGER.read_text())
    archived = set(ledger["files"]) | set(ledger["experiment_files"])
    failures = []
    for raw in paths:
        name = os.fsdecode(raw)
        if not name:
            continue
        file = ROOT / name
        if file.suffix.lower() in SUFFIXES or name in archived:
            failures.append(name)
        elif file.is_symlink():
            if file.resolve().suffix.lower() in SUFFIXES:
                failures.append(name)
        elif file.is_file():
            with file.open("rb") as stream:
                header = stream.read(256)
                if makefile(file) or dockerfile(file) or file.suffix in {".py", ".cgi", ".sh", ".ksh", ".bash", ".php", ".java"} or header.startswith(b"#!"):
                    failures.extend(f"{name}: {why}" for why in violations(file, header + stream.read()))
    if failures:
        raise SystemExit("\n".join(failures))
    print("Checked the Git checkout and historical boundaries")


def runtime():
    if not __debug__:
        raise SystemExit("Run qualification without optimization so assertions execute")
    if shutil.which("perl") or Path("/usr/bin/perl").exists():
        raise SystemExit("Use a clean qualification image without Perl")
    # HOME points at a fresh tmpfs in the qualification container.
    if shutil.which("java") is None or shutil.which("javac") is None:
        raise SystemExit("The Classic installer requires a JDK")
    for base in ("/usr/bin", "/usr/lib", "/usr/local", "/usr/share"):
        for item in Path(base).rglob("*"):
            if item.is_file() and (item.suffix.lower() in SUFFIXES or INTERPRETER.fullmatch(item.name.encode())
                                   or item.name.startswith("libperl.")):
                raise SystemExit(f"Unexpected interpreter asset: {item}")
    checks = [
        "Scripts/tests/check_diff_compare.py", "Scripts/tests/check_hpt_compare.py",
        "Scripts/tests/check_tm_utilities.py", "validation/perl-retirement/check.py",
        "validation/python-operator-tools/check.py", "validation/dtm-log-maintenance/check.py",
        "validation/perl-retirement/test_boundary.py", "validation/perl-retirement/check_configure.py",
        "validation/classic-web-cutover/write_barrier.py",
        "validation/dtm-python-worker/classic.py",
        "validation/dtm-python-worker/admin.py", "validation/dtm-python-worker/java.py",
        "validation/dtm-python-worker/continuity.py",
    ]
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s",
                    "validation/dashboard-triage", "-p", "test_replay.py"],
                   cwd=ROOT, check=True, timeout=120)
    for check in checks:
        print("Running", check, flush=True)
        subprocess.run([sys.executable, "-B", check], cwd=ROOT, check=True, timeout=180)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", action="store_true")
    if parser.parse_args().runtime:
        runtime()
    else:
        checkout()
