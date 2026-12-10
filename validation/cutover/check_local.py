"""Run B03–B05 against the isolated local Docker fixture image."""
import argparse
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import zipfile
from unittest.mock import patch

from cti.adoption import capture_git_inputs
from cti.catalog import Catalog
from cti.ingest import ROOT
from cti.native_catalog import resolve_plan
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.test_launcher import LOCAL, TestLauncher


def git(root, *args, data=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
           "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
    return subprocess.check_output(["git", "-C", str(root), *args], input=data, env=env).strip()


def capture_application(root):
    root.mkdir()
    git(root, "init", "-q")
    unit = "Applications/Cutover"
    prefix = f"cti_groups/{unit}/Src/"
    make = b"""compile:
	test "$$(cat Data)" = upper
	test "$$(cat data)" = lower
	test -L alias && test "$$(cat alias)" = upper
	./check-mode
	sleep 26
	dd if=/dev/zero of=large.tmp bs=1M count=9 status=none
	wc -c < large.tmp > size.txt
validate:
	test "$$(cat size.txt)" -eq 9437184
	: > compare.results
"""
    files = {"Data": ("100644", b"upper"), "data": ("100644", b"lower"),
             "alias": ("120000", b"Data"), "check-mode": ("100755", b"#!/bin/sh\nexit 0\n"),
             "Makefile": ("100644", make)}
    rows = []
    for name, (mode, content) in files.items():
        digest = git(root, "hash-object", "-w", "--stdin", data=content).decode()
        rows.append(f"{mode} {digest}\t{prefix}{name}\n")
    git(root, "update-index", "--index-info", data="".join(rows).encode())
    tree = git(root, "write-tree").decode()
    commit = git(root, "commit-tree", tree, "-m", "Case-sensitive application fixture").decode()
    entries = {"run.opt": Entry(0o644, f"export SELECTIONS={unit}\n".encode()),
               f"groups/{unit}/tmconfig": Entry(0o644, b"UNIT_DRIVER=application.pl\n")}
    paths = [prefix + name for name in files]
    return unit, pack(capture_git_inputs(root, commit, paths, entries))


def submit(launcher, test, image, ticket, scope=None):
    offered = next(item for item in launcher.catalog()["tests"] if item["id"] == test)
    choice = next(choice for choice in offered["choices"] if choice.get("scope") == scope)
    receipt = launcher.submit({"request_id": ticket, "machine": "local", "compiler": image,
                               "preset": choice["preset"], "tests": [test]})
    launcher.work_once(LOCAL)
    job, = launcher.status(receipt["id"])["jobs"]
    if job["state"] != "completed":
        raise AssertionError(job)
    return job["run_id"]


def attempt(catalog, run):
    item, = [item for item in catalog.items["attempt"].values() if item["run_id"] == run]
    assert item["status"] == "passed", item
    return item, {entry["path"]: entry["sha256"] for entry in catalog.manifests[item["id"]]["entries"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:cutover-local")
    args = parser.parse_args()
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", args.image], text=True).strip()
    platform = subprocess.check_output(["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"], text=True).strip()
    with tempfile.TemporaryDirectory(prefix="opencti-cutover-", dir="/private/tmp" if Path("/private/tmp").exists() else None) as temp:
        root = Path(temp).resolve()
        store = Store.create(root / "state")
        unit = "Regression/CrossFixture"
        packet = pack({"run.opt": Entry(0o644, f"export SELECTIONS={unit}\n".encode()),
                       f"groups/{unit}/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\n"),
                       f"groups/{unit}/Src/case.c": Entry(0o644, b"int fixture(void) {return 42;}\n")})
        resolve_plan(store, packet, image, compile_profile={
            "name": "riscv64-fixture", "platform": platform, "compiler": "/usr/bin/riscv64-linux-gnu-gcc",
            "sysroot": "/usr/riscv64-linux-gnu", "march": "rv64gc", "abi": "lp64d",
        })
        app, inputs = capture_application(root / "git")
        resolve_plan(store, inputs, image, resource_profile={
            "platform": platform, "cpus": 1, "memory_mib": 768, "pids": 128, "timeout_seconds": 90,
            "tmpfs_mib": 96, "file_mib": 16, "capture_mib": 12, "phase_timeout_seconds": 45,
        })
        # Only the application packet is needed after removing its original repository.
        shutil.rmtree(root / "git")
        with patch.object(TestLauncher, "work"):
            launcher = TestLauncher(ROOT, store, [store], {})
        try:
            compiled = submit(launcher, unit + "/case.c", image, "a" * 32, "compile-only")
            catalog = Catalog(store)
            item, files = attempt(catalog, compiled)
            obj = store.read_object(files["case.o"])
            assert item["test_scope"] == "compile-only" and int.from_bytes(obj[18:20], "little") == 243
            phases = [phase["phase"] for phase in catalog.ordered["phase"] if phase["attempt_id"] == item["id"]]
            assert phases == ["compile"], phases

            app_run = submit(launcher, app, image, "b" * 32)
            catalog = Catalog(store)
            item, files = attempt(catalog, app_run)
            assert store.read_object(files["size.txt"]).strip() == b"9437184"
            stream, size = store.open_verified_object(files["large.tmp"])
            with stream:
                assert size == 9437184
            source = catalog.portable[item["id"]]
            _, bundle = catalog.replay.bundle(item["id"], source)
            # Recreate work from the collected archive in a clean Linux filesystem.
            with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                (root / "work.tar").write_bytes(archive.read("work.tar"))
            mount = f"type=bind,source={root / 'work.tar'},target=/capture.tar,readonly"
            materializer = ROOT / "tools/cti_session/runtime.py"
            runtime_mount = f"type=bind,source={materializer},target=/runtime.py,readonly"
            verify = """
from pathlib import Path
from runpy import run_path
import subprocess
root = Path('/tmp/replay')
root.mkdir()
extract = run_path('/runtime.py')['extract_tree']
extract('/capture.tar', 'work', root, str(root), [str(root)])
work = root / 'Applications/Cutover'
assert (work / 'Data').read_text() == 'upper'
assert (work / 'data').read_text() == 'lower'
assert (work / 'alias').readlink().as_posix() == 'Data'
subprocess.run(['./check-mode'], cwd=work, check=True)
"""
            subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,exec",
                            "--mount", mount, "--mount", runtime_mount, image, "python3", "-c", verify], check=True)
        finally:
            launcher.close()
    print(json.dumps({"platform": platform, "compile_only": "RISC-V ELF, compile phase only",
                      "application": "26-second compile phase, 9 MiB output",
                      "restored": "case-distinct paths, executable mode and relative symlink"}, indent=2))


if __name__ == "__main__":
    main()
