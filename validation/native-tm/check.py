"""Compare the packaged TM.py with stock TM.pl using isolated Docker workers."""

import argparse
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.campaign_routes import stock_run
from cti.catalog import Catalog
from cti.snapshots import Entry, pack
from cti.store import Store, sha256

FIXTURE = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))
UNIT = "Regression/lno"
FIRST = UNIT + "/bug15841.c"
SECOND = UNIT + "/bug16160.c"
MASTER = f"groups/{UNIT}/Masters/bug15841.out"


def parity(root, package, original, legacy, native, platform, env, mismatch=False):
    root.mkdir()
    stock = {name: entry for name, entry in original.items() if name != "regression-suite.json"}
    inputs = dict(original)
    overrides = []
    if mismatch:
        stock["run.opt"] = Entry(0o644, stock["run.opt"].data +
                                 f"export SKIP_SELECTIONS={SECOND}\n".encode())
        stock[MASTER] = inputs[MASTER] = Entry(original[MASTER].mode, b"intentional TM.py comparison mismatch\n")
        overrides = ["-x", f"SKIP_SELECTIONS={SECOND}"]
    stock_files, _ = stock_run(DockerWorker(legacy, platform=platform), pack(stock))

    archive = root / "inputs.tar"
    raw = pack(inputs)
    archive.write_bytes(raw)
    store = Store.create(root / "state")
    tm = [package / "bin/TM.py", "--state-dir", store.root]

    def call(args, code=0):
        return FIXTURE["call"](args, root, env, code=code)

    plan = json.loads(call([*tm, "plan", "--archive", archive, "--image", native, *overrides]))
    expected = [FIRST] if mismatch else [FIRST, SECOND]
    assert plan["tests"] == expected and plan["platform"] == platform
    assert archive.read_bytes() == raw
    run = [*tm, "run", "--plan", plan["plan_id"], "--run-key", "parity"]
    status = int(mismatch)
    if mismatch:
        archive.unlink()
        result = json.loads(call(run, code=status))
    else:
        result = json.loads(call([*tm, "run", "--archive", archive, "--image", native, "--run-key", "parity"]))
        assert archive.read_bytes() == raw
        archive.unlink()
    assert result["plan_id"] == plan["plan_id"]
    assert result["dashboard_path"] == "/?run=" + result["run_id"]
    assert result["state"] == "completed" and result["totals"] == ([1, 0, 1] if mismatch else [2, 2, 0])
    assert sorted(name for name in stock_files if name.endswith(".result")) == [
        name.removesuffix(".c") + ".result" for name in expected]
    assert [attempt["test"] for attempt in result["attempts"]] == expected
    records = store.records()
    assert json.loads(call(run, code=status)) == result and store.records() == records

    catalog = Catalog(store)
    observed = {row["key"][2]: row["data"]["native_result"] for row in records
                if row["kind"] == "attempt" and "native_result" in row["data"]}
    results = {}
    for attempt in result["attempts"]:
        case = Path(attempt["test"]).stem
        prefix = f"{UNIT}/{case}"
        verdict = "DiffPgmOut" if mismatch else "SuccessExec"
        assert stock_files[prefix + ".result"].strip().decode() == attempt["tag"] == verdict
        manifest = {item["path"]: item["sha256"] for item in catalog.manifests[attempt["id"]]["entries"]}
        assert manifest[case + ".out"] == sha256(stock_files[prefix + ".out"])
        digest = sha256(inputs[f"groups/{UNIT}/Masters/{case}.out"].data)
        assert manifest[case + ".out.master"] == digest == catalog.portable[attempt["id"]][2]["expected.out"]
        phases = {phase["phase"]: phase["steps"][0]["argv"] for phase in observed[attempt["test"]]["phases"]}
        for phase, operand in (("compile", case + ".c"), ("link", case + ".o")):
            script = stock_files[f"{prefix}.{phase}.sh"].decode()
            command = shlex.split(next(line[2:] for line in script.splitlines() if line.startswith("# /usr/bin/gcc ")))
            for argv in (phases[phase], command):
                assert argv[0] == "/usr/bin/gcc" and {"-O3", "-include", "stdio.h", operand} <= set(argv), argv
        assert case in stock_files[prefix + ".run.sh"].decode() and phases["run"][0] == "./" + case
        results[attempt["test"]] = {"verdict": verdict, "baseline_sha256": digest,
                                     "output_sha256": manifest[case + ".out"], "argv": phases}

    evidence = {"selected": expected, "tm_py_exit": status, "same_run_key_is_idempotent": True, "cases": results}
    if mismatch:
        failed, = result["attempts"]
        _, data = catalog.replay.bundle(failed["id"], catalog.portable[failed["id"]])
        bundle = root / "failed.zip"
        bundle.write_bytes(data)
        cli = [package / "tools/cti-session", "--state-dir", root / "sessions"]
        session = json.loads(call([*cli, "open", "--bundle", bundle, "--json", "--no-attach"]))
        session_id = session["session_id"]
        try:
            assert session["readiness"]["replay_ready"], session
            replay = {"compile": 0, "run": 0, "compare": 1}
            for phase, code in replay.items():
                call([*cli, "phase", session_id, phase], code=code)
        finally:
            call([*cli, "remove", session_id])
        assert store.records() == records
        evidence["private_replay_exit_codes"] = replay
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-image", default="opencti:b06-regression")
    parser.add_argument("--stock-image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    legacy, platform = FIXTURE["inspect"](args.stock_image)
    native, native_platform = FIXTURE["inspect"](args.native_image)
    assert platform == native_platform == "linux/arm64"
    gcc = FIXTURE["versions"](DockerWorker(legacy, platform=platform))
    assert gcc == FIXTURE["versions"](DockerWorker(native, platform=platform))
    subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint",
                    "/bin/sh", native, "-ec", "! command -v perl"], check=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    original = FIXTURE["packet"](revision)
    initial_digest = sha256(pack(original))
    tmp = "/private/tmp" if Path("/private/tmp").exists() else None
    with tempfile.TemporaryDirectory(prefix="opencti-native-tm-", dir=tmp) as directory:
        root = Path(directory).resolve()
        archive = root / "native.tgz"
        subprocess.run([sys.executable, ROOT / "validation/perl-free/build_release.py",
                        "--output", archive], cwd=ROOT, check=True, capture_output=True)
        install = root / "installed"
        restricted = root / "path"
        restricted.mkdir()
        for name in ("docker", "python3"):
            (restricted / name).symlink_to(shutil.which(name))
        env = {**os.environ, "PATH": str(restricted)}
        assert shutil.which("perl", path=env["PATH"]) is None
        FIXTURE["call"]([sys.executable, ROOT / "tools/setup-opencti", "--install-dir", install,
                         "--archive", archive, "--sha256", sha256(archive.read_bytes()), "--port", "0"], root, env)
        package, = (install / "releases").iterdir()
        report = {
            "fixture_revision": revision, "platform": platform, "gcc": gcc,
            "stock_worker": legacy, "native_worker": native,
            "native_release_without_perl": True,
            "all_pass": parity(root / "pass", package, original, legacy, native, platform, env),
            "skip_and_compare_failure": parity(root / "failure", package, original, legacy, native, platform, env,
                                                mismatch=True),
        }
        assert sha256(pack(original)) == initial_digest
        report["fixture_archive_sha256"] = initial_digest
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
