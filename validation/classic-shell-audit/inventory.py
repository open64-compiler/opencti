"""Inventory the tracked .sh files and syntax-check their declared interpreters."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
CLEANUP = {"bin/CTItmpclean.sh", "Scripts/utils/cleanupFlowCollectHook.sh",
           "Scripts/utils/removeDotOsHook.sh", "Scripts/utils/gzipAllDotSHook.sh",
           "Scripts/utils/gzipSomeFiles.sh"}
LAUNCHERS = {"bin/inview.sh", "dtm/bin/inview.sh", "dtm/bin/osarch_exec.sh",
             "dtm/bin/rsh.sh", "Scripts/drivers/legacyTmUnitDriver.sh",
             "Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh"}
RUNTIME_DIRS = ("Scripts", "bin", "conf", "cti", "cti_groups", "cti_perf", "cti_regression",
                "dtm", "lib", "tools", "www", "validation/h20-pilot")


def git(*args, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=check, capture_output=True, text=True)


def interpreter(file):
    with file.open("rb") as source:
        line = source.readline().decode("utf-8", errors="replace").strip()
    if not line.startswith("#!"):
        return "", "none"
    declaration = line[2:].strip()
    args = shlex.split(declaration)
    first = Path(args.pop(0)).name
    if first == "env" and args and args[0] == "-S":
        args.pop(0)
    return declaration, Path(args[0]).name if first == "env" and args else first


def syntax(file, shell):
    if shell not in {"sh", "bash", "ksh"}:
        return "no-shebang" if shell == "none" else "non-shell"
    executable = shutil.which(shell)
    if not executable:
        return "interpreter-unavailable"
    result = subprocess.run([executable, "-n", str(file)], capture_output=True)
    return "pass" if result.returncode == 0 else "fail"


def family(name):
    if name in CLEANUP:
        return "1-host-or-workspace-cleanup"
    if name in LAUNCHERS:
        return "1-worker-launch"
    if name == "bin/ping_machines.sh":
        return "2-classic-machine-selection"
    if name == "validation/h20-pilot/run-cti-test.sh":
        return "2-released-python-launcher"
    if name.startswith(("bin/www/", "www/cgi-bin/")):
        return "2-classic-web"
    if name.startswith("Scripts/utils/"):
        return "3-classic-campaign-hook"
    if name.startswith("cti_groups/"):
        return "4-suite-owned"
    if name.startswith("validation/"):
        return "4-isolated-fixture-or-validation"
    return "3-classic-operator"


def references(name):
    # A basename match is a trace lead. It may be a mention or a shared alias.
    result = git("grep", "-I", "-l", "-F", "-e", Path(name).name, "--", *RUNTIME_DIRS, check=False)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr)
    return sorted(path for path in result.stdout.splitlines() if path != name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--syntax-only", action="store_true", help="read newline-delimited paths on stdin")
    parser.add_argument("--linux-syntax", type=Path, help="path to the ARM64 fixture syntax capture")
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    if args.syntax_only:
        for name in sorted(sys.stdin.read().splitlines()):
            _, shell = interpreter(ROOT / name)
            writer.writerow([name, syntax(ROOT / name, shell)])
        return
    paths = git("ls-files", "--", "*.sh").stdout.splitlines()
    linux = {}
    if args.linux_syntax:
        with args.linux_syntax.open() as captured:
            linux = dict(csv.reader(captured, delimiter="\t"))
    if args.linux_syntax and set(linux) != set(paths):
        raise ValueError("The Linux capture must cover exactly the tracked .sh files.")
    counts = Counter()
    writer.writerow(["review_group", "path", "declared_interpreter", "macos_syntax",
                     "linux_arm64_syntax", "basename_matches", "example_reference_paths"])
    for name in sorted(paths, key=lambda path: (family(path), path)):
        declaration, shell = interpreter(ROOT / name)
        result = syntax(ROOT / name, shell)
        counts[result] += 1
        refs = references(name)
        writer.writerow([family(name), name, declaration or "none", result, linux.get(name, "unchecked"),
                         len(refs), ", ".join(refs[:4]) or "-"])
    print(f"{len(paths)} tracked .sh files. Local syntax results {dict(sorted(counts.items()))}.", file=sys.stderr)


if __name__ == "__main__":
    main()
