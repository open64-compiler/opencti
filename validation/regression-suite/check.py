"""Run the B06 qualification in fresh Linux containers and a private store."""

import argparse
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import tarfile
from unittest.mock import patch
import zipfile

from cti.catalog import Catalog
from cti.ingest import ROOT
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.replay import BASELINE
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.adapters.regression_catalog import ResolutionError

UNIT = "Regression/DeclaredC"
SOURCE = f"groups/{UNIT}/Src/"
MASTER = f"groups/{UNIT}/Masters/"
RUNTIME_CASES = ("pass.c", "mismatch.c")
DIAGNOSTIC_CASES = ("diagnostic.c", "diagnostic-mismatch.c", "unexpected-pass.c", "crash.c")
CASES = RUNTIME_CASES + DIAGNOSTIC_CASES
COMPILER = "/usr/local/bin/b06-cc"
DIAGNOSTIC = b"error: #error B06 required diagnostic\n"
VERDICTS = {
    "pass.c": ("passed", "SuccessExec"),
    "mismatch.c": ("failed", "DiffPgmOut"),
    "diagnostic.c": ("passed", "SuccessExec"),
    "diagnostic-mismatch.c": ("failed", "DiagnosticMismatch"),
    "unexpected-pass.c": ("failed", "CompileBadPass"),
    "crash.c": ("failed", "CompilerCrash"),
}


def fixture(platform):
    cases = {
        name: {
            "pre_compile": {"script": "generate", "outputs": ["generated.h"]},
            "auxiliary": ["helper.c"],
            "post_run": {"script": "note-result", "outputs": ["post-run.txt"]},
            "output_filters": ["strip-prefix", "normalize-value"],
        } for name in RUNTIME_CASES
    }
    cases.update({name: {"diagnostic": {"baseline": Path(name).stem + ".err", "exit_code": 1}}
                  for name in DIAGNOSTIC_CASES})
    declaration = {"schema": "opencti.regression-suite/v1", "unit": UNIT,
                   "worker": {"platform": platform, "compiler": COMPILER}, "cases": cases}
    # GCC's C-locale diagnostic prefix is tested exactly. Suppress caret and color.
    entries = {
        "regression-suite.json": Entry(0o644, json.dumps(declaration).encode()),
        "run.opt": Entry(0o644, f'export SELECTIONS={UNIT}\nexport TESTS="{" ".join(CASES)}"\n'.encode()),
        f"groups/{UNIT}/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\n"
            b'CC_OPTIONS="-fno-diagnostics-show-caret -fdiagnostics-color=never"\n'
            b"RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n"),
        SOURCE + "helper.c": Entry(0o644, b'#include "generated.h"\nint helper(void) { return GENERATED; }\n'),
        SOURCE + "generate": Entry(0o755, b"#!/bin/sh\nset -eu\nprintf '#define GENERATED 42\\n' > generated.h\n"),
        SOURCE + "note-result": Entry(0o755, b"#!/bin/sh\nset -eu\nprintf 'post run\\n' > post-run.txt\n"),
        SOURCE + "strip-prefix": Entry(0o755, b"#!/bin/sh\nexec /usr/bin/sed 's/^TRACE://' -- \"$1\"\n"),
        SOURCE + "normalize-value": Entry(0o755, b"#!/bin/sh\nexec /usr/bin/sed 's/^VALUE=/value=/' -- \"$1\"\n"),
        MASTER + "pass.out": Entry(0o644, b"value=42\n"),
        MASTER + "mismatch.out": Entry(0o644, b"value=43\n"),
    }
    for name in RUNTIME_CASES:
        entries[SOURCE + name] = Entry(0o644, b'#include <stdio.h>\nint helper(void);\n'
            b'int main(void) { return printf("TRACE:VALUE=%d\\n", helper()) < 0; }\n')
    for name in DIAGNOSTIC_CASES:
        entries[SOURCE + name] = Entry(0o644, b"#error B06 required diagnostic\n" if name.startswith("diagnostic")
                                        else b"int fixture(void) { return 0; }\n")
        expected = (f"{name}:1:2: ".encode() + DIAGNOSTIC) if name != "diagnostic-mismatch.c" else b"other diagnostic\n"
        entries[MASTER + Path(name).stem + ".err"] = Entry(0o644, expected)
    return entries


REPLAY = """
from pathlib import Path
from runpy import run_path
import json
import subprocess
import sys

runtime = run_path('/runtime.py')
bundle = Path('/capture')
metadata = json.loads((bundle / 'session.json').read_text())
destinations = [tree['destination'] for tree in metadata['trees']]
for tree in metadata['trees']:
    path = Path(tree['destination'])
    if tree['id'] == 'baseline':
        assert tree['read_only']
        assert path.joinpath('expected.out').is_file()
        continue
    path.mkdir(parents=True)
    source = tree['source']
    archive = bundle / source['archive']
    assert runtime['sha'](archive) == source['sha256']
    runtime['extract_tree'](archive, source['prefix'], path, str(path), destinations)
work = Path(next(tree['destination'] for tree in metadata['trees'] if tree['id'] == 'work')) / metadata['test_directory']
plan = {**metadata, 'session_id': 'b06-fixture', 'cwd': str(work),
        'environment_path': str(work / metadata['environment'])}
readiness = runtime['check'](plan, initial=True)
assert readiness['replay_ready'], readiness
# Before running saved phases
for name, commands in metadata['phases'].items():
    for command in commands:
        result = subprocess.run(['/bin/bash', '-ec', '. ./opencti-replay.env; exec "./$1"', 'b06', command], cwd=work)
        if result.returncode:
            assert name == sys.argv[1] and result.returncode == int(sys.argv[2]), (name, result.returncode)
            raise SystemExit(0)
raise SystemExit(0 if sys.argv[2] == '0' else 'missing replay failure')
"""


def replay(catalog, root, identifier, case, image, platform, phase, code, *, before_phases=""):
    directory = root / Path(case).stem
    directory.mkdir()
    _, bundle = catalog.replay.bundle(identifier, catalog.portable[identifier])
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        for basename in ("session.json", "work.tar", "inputs.tar"):
            (directory / basename).write_bytes(archive.read(basename))
        with tarfile.open(fileobj=io.BytesIO(archive.read("baseline.tar"))) as master:
            (directory / "expected.out").write_bytes(master.extractfile("baseline/expected.out").read())
    mount = f"type=bind,source={directory},target=/capture,readonly"
    baseline = f"type=bind,source={directory / 'expected.out'},target={BASELINE}/expected.out,readonly"
    runtime = f"type=bind,source={ROOT / 'tools/cti_session/runtime.py'},target=/runtime.py,readonly"
    procedure = REPLAY.replace("# Before running saved phases", before_phases)
    subprocess.run(["docker", "run", "--rm", "--platform", platform, "--network", "none", "--read-only",
                    "--tmpfs", "/tmp:rw,exec", "--mount", mount, "--mount", baseline, "--mount", runtime,
                    "--entrypoint", "/usr/bin/python3", image, "-B", "-c", procedure, phase, str(code)], check=True)
    shutil.rmtree(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:b06-regression")
    args = parser.parse_args()
    image, platform = subprocess.check_output(["docker", "image", "inspect", "--format",
        "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True).split()
    subprocess.run(["docker", "run", "--rm", "--platform", platform, "--network", "none", "--read-only",
                    "--entrypoint", "/bin/sh", image, "-ec", "! command -v perl"], check=True)
    compiler = subprocess.check_output(["docker", "run", "--rm", "--platform", platform, "--network", "none",
        "--read-only", "--entrypoint", COMPILER, image, "--version"], text=True).splitlines()[0]
    with tempfile.TemporaryDirectory(prefix="opencti-b06-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as temp:
        root = Path(temp).resolve()
        store = Store.create(root / "state")
        entries = fixture(platform)
        source_archive = root / "original.tar"
        source_archive.write_bytes(pack(entries))
        # A missing filter is rejected before a Docker preflight or dispatch.
        missing = {name: value for name, value in entries.items() if name != SOURCE + "strip-prefix"}
        with patch("cti.native_catalog.regression_preflight", side_effect=AssertionError("unexpected worker contact")):
            try:
                resolve_plan(store, pack(missing), image, native_only=True)
            except ResolutionError as error:
                assert error.code == "missing_regression_dependency" and "strip-prefix" in str(error)
            else:
                raise AssertionError("an incomplete suite was accepted")
        plan = resolve_plan(store, source_archive.read_bytes(), image, native_only=True)
        source_archive.unlink()
        result = execute(store, prepare(store, plan["id"])["run_key"])
        assert result["state"] == "completed" and result["totals"] == [6, 2, 4], result
        catalog = Catalog(store)
        by_case = {item["test"].rsplit("/", 1)[-1]: item for item in result["attempts"]}
        for name, expected in VERDICTS.items():
            item = by_case[name]
            assert (item["status"], item["tag"]) == expected, item
        item = by_case["mismatch.c"]
        files = {entry["path"]: entry["sha256"] for entry in catalog.manifests[item["id"]]["entries"]}
        for filename, expected in {
                "mismatch.out": b"TRACE:VALUE=42\n", "mismatch.out.filter-1": b"VALUE=42\n",
                "mismatch.out.filter-2": b"value=42\n", "generated.h": b"#define GENERATED 42\n",
                "post-run.txt": b"post run\n", "mismatch.out.master": b"value=43\n"}.items():
            assert store.read_object(files[filename]) == expected, filename
        assert store.read_object(files["helper.o"]).startswith(b"\x7fELF")
        observations = [row for row in catalog.ordered["phase"] if row["attempt_id"] == item["id"]]
        phases = [row["phase"] for row in sorted(observations, key=lambda row: row["order"])]
        assert phases == ["setup", "aux-build", "compile", "link", "run", "post-run", "compare"], phases
        crash, = [row for row in catalog.ordered["phase"] if row["attempt_id"] == by_case["crash.c"]["id"]]
        assert crash["process_signal"] == "SIGSEGV", crash
        diagnostics = [row for row in catalog.ordered["phase"] if row["attempt_id"] == by_case["diagnostic.c"]["id"]]
        assert diagnostics[0]["outcome"] == "expected_rejection", diagnostics
        evidence = {entry["sha256"] for case in CASES
                    for entry in catalog.manifests[by_case[case]["id"]]["entries"]}
        before = [(digest, store.read_object(digest)) for digest in evidence]
        for case, phase, code in (("mismatch.c", "compare", 1), ("diagnostic.c", "compile", 0),
                                  ("diagnostic-mismatch.c", "compile", 1)):
            replay(catalog, root, by_case[case]["id"], case, image, platform, phase, code)
        assert all(store.read_object(digest) == data for digest, data in before)
    print(json.dumps({"platform": platform, "compiler": compiler, "perl_on_path": False, "image_id": image,
                      "case_results": VERDICTS, "runtime_phase_order": phases,
                      "filter_stages": ["TRACE:VALUE=42", "VALUE=42", "value=42"],
                      "compiler_crash": "fixture-injected SIGSEGV",
                      "missing_helper": "blocked before worker contact",
                      "fresh_replay": {"mismatch.c": 1, "diagnostic.c": 0, "diagnostic-mismatch.c": 1},
                      "original_evidence_verified": True}, indent=2))


if __name__ == "__main__":
    main()
