"""Qualify current Python contracts and inventory the exact Git tree under test."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def inventory(tree):
    """Inventory the complete tracked tree, including paths with case collisions."""
    rows = []
    for row in git("ls-tree", "-r", "-z", tree).split("\0"):
        if not row:
            continue
        metadata, path = row.split("\t", 1)
        mode, kind, identity = metadata.split()
        if kind != "blob":
            raise ValueError(f"Pin embedded repositories separately: {path}")
        rows.append({"path": path, "mode": mode, "blob": identity})
    return rows


def check():
    if not __debug__:
        raise ValueError("The qualification suite requires enabled Python assertions")
    revision = git("rev-parse", "--verify", "HEAD")
    tree = git("rev-parse", revision + "^{tree}")
    rows = inventory(tree)
    # Reconcile case-colliding test corpora via Git objects. The live controller,
    # schemas and dashboard tests must be clean at this revision.
    paths = ["cti", "tools", "Scripts", "dtm", "bin", "lib", "conf", "tests", "doc",
             "validation", "configure.py", "web"]
    def check_sources():
        subprocess.run(["git", "diff", "--quiet", revision, "--", *paths], check=True, cwd=ROOT)
        if git("ls-files", "--others", "--exclude-standard", "--", *paths):
            raise ValueError("Commit pending source and test files before qualification")
        if git("rev-parse", "HEAD") != revision:
            raise ValueError("HEAD changed during qualification")

    check_sources()
    checks = [
        [sys.executable, "-B", "validation/phase0/contracts/validate.py"],
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "validation/phase0/contracts"],
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/session_cli"],
        ["node", "tests/session_cli/test_dashboard_links.js"],
        [sys.executable, "-B", "validation/perl-retirement/source_gate.py"],
        [sys.executable, "-B", "-W", "error", "doc/tools/build_docs.py", "--check"],
    ]
    results = []
    for cmd in checks:
        result = subprocess.run(cmd, cwd=ROOT, text=True, timeout=240, capture_output=True)
        print(result.stdout, result.stderr, file=sys.stderr, flush=True)
        result.check_returncode()
        results.append({"command": cmd[1:], "status": "passed"})
    check_sources()
    return {"schema": "opencti.phase0-current/v1", "revision": revision, "tree": tree,
            "checks": results, "tracked_files": len(rows), "inventory": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="new JSON report outside the checkout")
    target = parser.parse_args().output.resolve()
    if target.is_relative_to(ROOT):
        parser.error("Choose a new report outside the checkout")
    report = check()
    with target.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(report["revision"], report["tree"], report["tracked_files"], "tracked files", len(report["checks"]), "checks passed")
