"""Check the migrated comparator against fixed expected results."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
UTILS = ROOT / "Scripts" / "utils"
ENV = {**os.environ, "CTI_HOME": str(ROOT), "LC_ALL": "C"}


def invoke(command, directory, env):
    result = subprocess.run(command, cwd=directory, env=env, capture_output=True, check=False)
    return result.returncode, result.stdout, result.stderr


def check_leaf(directory):
    command = [sys.executable, str(UTILS / "diffCompare.py")]
    report = directory / "result.out.diff"
    current = directory / "result.out"
    master = directory / "reference.out"
    cases = (
        ("exact match", b"value\n", b"value\n", "Mismatch"),
        ("whitespace match", b"v a l u e\n", b"value\n", "Mismatch"),
        ("different output", b"observed\n", b"original\n", "Mismatch"),
        ("binary output", b"a\0\n", b"b\0\n", "DiffCcLdMsg"),
        ("missing current", None, b"original\n", "Mismatch"),
        ("missing master", b"observed\n", None, "Mismatch"),
        ("invalid argument", b"observed\n", b"original\n", ""),
    )
    for label, actual, original, tag in cases:
        current.unlink(missing_ok=True)
        master.unlink(missing_ok=True)
        if actual is not None:
            current.write_bytes(actual)
        if original is not None:
            master.write_bytes(original)
        report.unlink(missing_ok=True)
        code, stdout, stderr = invoke([*command, "case", current.name, master.name, tag], directory, ENV)
        if actual is None or original is None or not tag:
            assert code == 1 and not stdout and stderr and not report.exists(), label
        else:
            mismatch = actual != original and label != "whitespace match"
            assert (code, stdout, stderr) == (0, (tag + "\n").encode() if mismatch else b"", b""), label
            assert bool(report.read_bytes()) == mismatch, label
        if original is not None:
            assert master.read_bytes() == original, label
    (directory / "value with spaces.out").write_bytes(b"observed\n")
    result = invoke(
        [*command, "case", "value with spaces.out", master.name, "Mismatch"], directory, ENV
    )
    assert result == (0, b"Mismatch\n", b""), result
    assert (directory / "value with spaces.out.diff").is_file()
    print("Leaf comparisons passed for seven fixtures. Python also handled a path with spaces.")


def check_callers(directory):
    for name, tag in (("outDiff", "DiffPgmOut"), ("errDiff", "DiffCcLdMsg")):
        case = directory / name
        case.mkdir()
        (case / "observed").write_bytes(b"supplied\n")
        (case / "master").write_bytes(b"approved\n")
        result = invoke([sys.executable, str(UTILS / (name + ".py")), "case", "observed", "master"], case, ENV)
        assert result == (0, (tag + "\n").encode(), b""), result
        assert (case / "observed.diff").read_bytes() == b"1c1\n< supplied\n---\n> approved\n"


def main():
    with TemporaryDirectory(prefix="opencti-diff-") as path:
        check_leaf(Path(path))
        check_callers(Path(path))


if __name__ == "__main__":
    main()
