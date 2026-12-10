"""Run the React progress acceptance with isolated local Docker and Chromium."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.catalog import Catalog, identity
from cti.native_catalog import CAMPAIGN, prepare, resolve_plan
from cti.native_harness import execute, latest
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store, sha256
from tools.cti_session.cli import Sessions

UNIT = "Regression/Progress"
CASES = ("a_failure", "b_slow")
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def packet(live_phases=False):
    prefix = f"groups/{UNIT}"
    options = f"""export SELECTIONS={UNIT}
export TESTS="a_failure.c b_slow.c"
export DATA_MODE=
export DATA_MODE_CHECK=false
export CC=/usr/bin/gcc
export OPT_LEVEL=2
export MASTER_FILE_PATH="../Masters"
export RUN_TESTS_CHECK_EXIT=true
export RUN_TESTS_PAD_OUTPUT=false
"""
    manifest = {"schema": "opencti.regression-suite/v1", "unit": UNIT,
                "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
                "cases": {case + ".c": {"allow_overrides": True} for case in CASES}}
    files = {
        "run.opt": options,
        "regression-suite.json": json.dumps(manifest),
        "groups/Regression/tmconfig": "CHILDREN=Progress\nUNIT_DRIVER=regression.pl\nTIME_LIMIT=1\n",
        f"{prefix}/Src/a_failure.c": '#include <stdio.h>\nint main(void) { puts("actual"); return 0; }\n',
        f"{prefix}/Masters/a_failure.out": "original baseline\n",
        f"{prefix}/Src/b_slow.c": ('#include <stdio.h>\n#include <unistd.h>\n'
                                  'int main(void) { sleep(20); puts("slow pass"); return 0; }\n'),
        f"{prefix}/Masters/b_slow.out": "slow pass\n",
    }
    for case in CASES:
        files[f"{prefix}/Src/{case}.tmconfig"] = "RUN_TESTS=true\nLINK_TESTS_EXE=true\nOUTPUT_COMPARE=true\n"
    if live_phases:
        # Keep all three holds comfortably inside the stock 30-second worker deadline.
        files[f"{prefix}/Src/b_slow.c"] = files[f"{prefix}/Src/b_slow.c"].replace("sleep(20)", "sleep(12)")
        manifest["cases"]["b_slow.c"]["output_filters"] = ["phase-delay"]
        files["regression-suite.json"] = json.dumps(manifest)
        files[f"{prefix}/Src/b_slow.tmconfig"] += 'CC_OPTIONS="-wrapper ./phase-delay"\n'
        files[f"{prefix}/Src/phase-delay"] = """#!/bin/sh
if [ "$#" -eq 1 ]; then
    /usr/bin/sleep 6
    exec /usr/bin/cat -- "$1"
fi
case "$1" in */cc1) /usr/bin/sleep 6;; esac
exec "$@"
"""
    return pack({name: Entry(0o755 if name.endswith("/phase-delay") else 0o644, text.encode())
                 for name, text in files.items()})


def verify_controller_reconnect(root, image):
    store = Store.create(root / "controller-reconnect")
    plan = resolve_plan(store, packet(live_phases=True), image, late=("TESTS=b_slow.c",))
    prepared = prepare(store, plan["id"], "controller-reconnect")
    attempt_id = prepared["attempts"][0]["id"]
    key = [CAMPAIGN, prepared["run_key"], UNIT + "/b_slow.c", "original"]
    worker = root / "staged-worker.py"
    worker.write_bytes((ROOT / "cti/phase_worker.py").read_bytes() + b"\n# Staged before controller replacement.\n")
    start = """import sys
from pathlib import Path
import cti.native_harness as harness
harness.WORKER_SOURCE = Path(sys.argv.pop(1))
raise SystemExit(harness.main())
"""
    try:
        controller = subprocess.Popen([sys.executable, "-c", start, str(worker),
                                       "--state-dir", str(store.root), "run", prepared["run_key"]],
                                      cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 20
            while controller.poll() is None and time.monotonic() < deadline:
                record = latest(store.records(), "attempt", key)
                if record:
                    dispatch = record["data"].get("native_dispatch", {})
                    events = record["data"].get("native_progress", {}).get("events", [])
                    if dispatch.get("container_id") and {"phase": "run", "state": "running"} in events:
                        break
                time.sleep(0.1)
            else:
                raise AssertionError("Did not observe the live worker's runtime phase")
        finally:
            if controller.poll() is None:
                controller.kill()
            controller.communicate(timeout=10)

        store.recover()
        view = Catalog(store).run_progress(prepared["run_id"], "")["attempts"]["items"][0]
        assert view["id"] == attempt_id and {"phase": "run", "state": "running"} in view["phase_progress"]
        finished = execute(store, prepared["run_key"])
        assert finished["totals"] == [1, 1, 0]
        recovered = latest(store.records(), "attempt", key)["data"]
        assert recovered["native_dispatch"] == dispatch
        assert recovered["native_dispatch"]["program_sha256"] == sha256(worker.read_bytes())
        assert recovered["native_progress"]["events"][:len(events)] == events
        return {"same_container": True, "staged_worker_retained": True, "active_phase_recovered": "run"}
    finally:
        remove_fixture_workers(store, image)


def remove_fixture_workers(store, image):
    dispatches = {identity("attempt", row["key"]): row["data"]["native_dispatch"]
                  for row in store.records() if row["kind"] == "attempt" and "native_dispatch" in row["data"]}
    docker = DockerWorker(image, platform="linux/arm64")
    for attempt, dispatch in dispatches.items():
        scope = dispatch["scope"]
        name = f"opencti-native-{scope[:16]}-{attempt}"
        container = docker.inspect(name, attempt, scope, dispatch["container_id"])
        if container is not None:
            if container.state == "running":
                docker.stop(container)
            docker.remove(container)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:b06-regression", help="locally loaded Linux ARM64 GCC image")
    parser.add_argument("--phases", action="store_true", help="hold compile and compare open for browser assertions")
    parser.add_argument("--screenshot", type=Path, help="optional scratch screenshot of the active run")
    args = parser.parse_args()
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.image], text=True,
    ).split()
    assert platform == "linux/arm64"
    env = dict(os.environ)
    if Path(DEFAULT_CHROME).is_file():
        env.setdefault("CTI_CHROME_PATH", DEFAULT_CHROME)
    assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium browser"
    temp_root = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="opencti-run-progress-", dir=temp_root) as directory:
        store = Store.create(Path(directory).resolve() / "state")
        plan = resolve_plan(store, packet(args.phases), image)
        assert [test["id"] for test in plan["tests"]] == [UNIT + "/" + case + ".c" for case in CASES]
        server = make_server(0, store.root, enable_launcher=True, enable_replay=True)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            result = subprocess.run(["node", str(HERE / "browser.cjs"), f"http://127.0.0.1:{server.server_address[1]}",
                                     image, str(ROOT / "tools/cti-session"), str(store.root / "debug-sessions"),
                                     str(args.screenshot.resolve()) if args.screenshot else "", "phases" if args.phases else ""],
                                    cwd=ROOT, env=env, text=True, capture_output=True, timeout=100)
            assert result.returncode == 0, result.stdout + result.stderr
            evidence = json.loads(result.stdout)
            if args.phases:
                # Rebuild from the committed journal rather than the browser or the worker spool.
                store.recover()
                attempt = next(row for row in reversed(store.records())
                               if row["kind"] == "attempt" and row["key"][2] == UNIT + "/b_slow.c")
                assert attempt["data"]["status"] == "passed"
                events = attempt["data"]["native_progress"]["events"]
                assert [(event["phase"], event["state"]) for event in events] == [
                    (phase, state) for phase in ("compile", "link", "run", "compare")
                    for state in ("running", "continue")
                ], events
                evidence["phases_recovered_from_journal"] = events
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
            remove_fixture_workers(store, image)
            # Clean sessions even if a browser assertion failed after the POST.
            session_root = store.root / "debug-sessions"
            if session_root.exists():
                for row in store.records():
                    if row["kind"] == "session" and row["data"].get("capsule") == "cti-session/v1":
                        Sessions(session_root).remove(row["key"][-1], quiet=True)
        if args.phases:
            evidence["controller_reconnect"] = verify_controller_reconnect(store.root.parent, image)
    print(json.dumps({"worker_image": image, "platform": platform, **evidence}, indent=2))


if __name__ == "__main__":
    main()
