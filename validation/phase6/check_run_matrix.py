"""Run a combined CPU suite and follow a real regression into an independent replay."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.test_manager import DEFAULT_OPTIONS
from tools.cti_session.cli import Sessions
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke, phases
from validation.phase6.docker_inventory import inventory


def packet(revision):
    options = (DEFAULT_OPTIONS + 'export SELECTIONS="Regression/ProjectA Regression/ProjectB"\n'
               f'export CC=/opt/open64/bin/opencc CC_OPTIONS=-DINTEGRATION_REVISION={revision}\n')
    config = (b'UNIT_DRIVER=regression.pl\nMASTER_FILE_PATH=../Masters\nOUTPUT_COMPARE=true\n'
              b'RUN_TESTS_CHECK_EXIT=true\nRUN_TESTS_PAD_OUTPUT=false\n')
    unchanged = b'#include <stdio.h>\nint main(void) { puts("contract 1"); return 0; }\n'
    shared_flag = (b'#include <stdio.h>\nint main(void) { printf("contract %d\\n", INTEGRATION_REVISION); '
                   b'return 0; }\n')
    files = {"run.opt": Entry(0o644, options.encode())}
    for group, source in (("ProjectA", unchanged), ("ProjectB", shared_flag)):
        unit = "groups/Regression/" + group
        files.update({unit + "/tmconfig": Entry(0o644, config), unit + "/Src/contract.c": Entry(0o644, source),
                      unit + "/Masters/contract.out": Entry(0o644, b"contract 1\n")})
    return pack(files)


def run(store, image, key, revision):
    plan = resolve_plan(store, packet(revision), image, native_only=True)
    prepare(store, plan["id"], key)
    return execute(store, key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    before = inventory()
    store = Store.create(output / "state")
    baseline = run(store, args.image, "integration-reference", 1)
    current = run(store, args.image, "integration-candidate", 2)
    require(baseline["totals"] == [2, 2, 0] and current["totals"] == [2, 1, 1],
            f"unexpected combined results: {baseline['attempts']} vs {current['attempts']}")
    case = next(item for item in current["attempts"] if item["tag"] == "DiffPgmOut")
    require(case["test"] == "Regression/ProjectB/contract.c", "wrong project failed")
    original = store.records()
    primary = Store.create(output / "primary")
    sessions = store.root / "debug-sessions"
    try:
        with make_server(0, primary.root, overview_sources=[f"Combined compiler control={store.root}"], enable_replay=True) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_address[1]}"
                subprocess.run(["node", "validation/phase6/matrix_browser.cjs", origin, case["id"], str(output)],
                               cwd=ROOT, timeout=210, check=True)
            finally:
                server.shutdown()
                thread.join()
        browser = json.loads((output / "matrix-browser.json").read_bytes())
        phases(sessions, browser["session_id"], 1)
    finally:
        engine = Sessions(sessions)
        for document in sessions.glob("*/session.json"):
            engine.remove(document.parent.name, quiet=True)
    require([row for row in store.records() if row["kind"] != "session"] == original and not primary.records(),
            "drill-down changed a result or recorded the session in the wrong store")
    require(inventory() == before, "combined qualification left OpenCTI Docker resources")
    record = {"checked_at": datetime.now(timezone.utc).isoformat(), "worker_image": args.image, "baseline": baseline,
              "candidate": current, "browser": browser, "replay": {"compile": 0, "run": 0, "compare": 1},
              "control": "A shared compiler flag changed between combined runs. Both groups used the same Open64 worker."}
    receipt = output / "receipt.json"
    receipt.write_text(json.dumps(record, indent=2) + "\n")
    print(receipt)


if __name__ == "__main__":
    main()
