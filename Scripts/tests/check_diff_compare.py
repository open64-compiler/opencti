"""Check the migrated comparator against the retained Perl implementation."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
UTILS = ROOT / "Scripts" / "utils"
sys.path.insert(0, str(ROOT))
from validation.retired_perl import oracle_root
PERL = shutil.which("perl")
ENV = {**os.environ, "CTI_HOME": str(ROOT), "LC_ALL": "C"}


def invoke(command, directory, env):
    result = subprocess.run(command, cwd=directory, env=env, capture_output=True, check=False)
    return result.returncode, result.stdout, result.stderr


def check_leaf(directory):
    commands = ([PERL, str(oracle_root() / "Scripts/utils/diffCompare.pl")], [sys.executable, str(UTILS / "diffCompare.py")])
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
        outputs = []
        for command in commands:
            report.unlink(missing_ok=True)
            response = invoke([*command, "case", current.name, master.name, tag], directory, ENV)
            outputs.append((response, report.read_bytes() if report.is_file() else None))
        assert outputs[0] == outputs[1], (label, outputs)
        if original is not None:
            assert master.read_bytes() == original, label
    (directory / "value with spaces.out").write_bytes(b"observed\n")
    result = invoke(
        [*commands[1], "case", "value with spaces.out", master.name, "Mismatch"], directory, ENV
    )
    assert result == (0, b"Mismatch\n", b""), result
    assert (directory / "value with spaces.out.diff").is_file()
    print("Leaf parity passed for seven fixtures. Python also handled a path with spaces.")


def check_callers(directory):
    python_path = str(Path(sys.executable).resolve().parent) + os.pathsep + ENV["PATH"]
    without_python = directory / "legacy-bin"
    without_python.mkdir()
    for name in ("diff", "sh", "uname", "hostname"):
        if source := shutil.which(name):
            (without_python / name).symlink_to(source)
    archived = oracle_root() / "Scripts/utils"
    for name, replacement, tag in (
        ("outDiff.pl", "outDiff.py", "DiffPgmOut"),
        ("errDiff.pl", "errDiff.py", "DiffCcLdMsg"),
        ("codegen/codegenDotzOutDiff.pl", "codegen/codegenDotzOutDiff.pl", "ScriptTestFailure"),
    ):
        observations = []
        for label, command, env in (
            ("old", [PERL, str(archived / name)], {**ENV, "PATH": str(without_python), "CTI_PERL": PERL}),
            ("python", ([PERL] if replacement.endswith(".pl") else []) + [str(UTILS / replacement)],
             {**ENV, "PATH": python_path, "CTI_PERL": str(directory / "no-perl")}),
        ):
            case = directory / (label + "-" + Path(name).stem)
            case.mkdir()
            (case / "observed").write_bytes(b"supplied\n")
            (case / "master").write_bytes(b"approved\n")
            if name.startswith("codegen/"):
                (case / "Result").mkdir()
                (case / "Result" / "test.log").write_bytes(b"collected\n")
            code, stdout, stderr = invoke([*command, "case", "observed", "master"], case, env)
            assert (code, stdout) == (0, (tag + "\n").encode()), (name, label, code, stdout, stderr)
            artifact = case / ("observed.Result.diff" if name.startswith("codegen/") else "observed.diff")
            observations.append((code, stdout, stderr, artifact.read_bytes()))
        assert observations[0] == observations[1], (name, observations)
    print("Runtime, diagnostic and codegen comparison callers matched the archived Perl wrappers.")


def main():
    if PERL is None:
        raise SystemExit("Install Perl to run the compatibility comparison.")
    with TemporaryDirectory(prefix="opencti-diff-parity-") as path:
        directory = Path(path)
        check_leaf(directory)
        check_callers(directory)


if __name__ == "__main__":
    main()
