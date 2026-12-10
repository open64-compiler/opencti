"""Run the React progress acceptance with isolated local Docker and Chromium."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.native_catalog import resolve_plan
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store
from tools.cti_session.cli import Sessions

UNIT = "Regression/Progress"
CASES = ("a_failure", "b_slow")
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def packet():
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
    return pack({name: Entry(0o644, text.encode()) for name, text in files.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:b06-regression", help="locally loaded Linux ARM64 GCC image")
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
        plan = resolve_plan(store, packet(), image)
        assert [test["id"] for test in plan["tests"]] == [UNIT + "/" + case + ".c" for case in CASES]
        server = make_server(0, store.root, enable_launcher=True, enable_replay=True)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            result = subprocess.run(["node", str(HERE / "browser.cjs"), f"http://127.0.0.1:{server.server_address[1]}",
                                     image, str(ROOT / "tools/cti-session"), str(store.root / "debug-sessions"),
                                     str(args.screenshot.resolve()) if args.screenshot else ""],
                                    cwd=ROOT, env=env, text=True, capture_output=True, timeout=100)
            assert result.returncode == 0, result.stdout + result.stderr
            evidence = json.loads(result.stdout)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
            # Clean sessions even if a browser assertion failed after the POST.
            session_root = store.root / "debug-sessions"
            if session_root.exists():
                for row in store.records():
                    if row["kind"] == "session" and row["data"].get("capsule") == "cti-session/v1":
                        Sessions(session_root).remove(row["key"][-1], quiet=True)
    print(json.dumps({"worker_image": image, "platform": platform, **evidence}, indent=2))


if __name__ == "__main__":
    main()
