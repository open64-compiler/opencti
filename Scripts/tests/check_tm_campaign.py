"""Compare a complete stock Test Manager run before and after the helper port."""

import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.campaign_routes import STOCK
from cti.ingest import archive_files
from cti.snapshots import pack
from cti.store import sha256

CASE = "Regression/lno/bug15841"
SKIPPED = "Regression/lno/bug16160"
HELPERS = ("Scripts/tmUtilities.pl", "Scripts/tmUtilities.py", "Scripts/drivers/lib/invokeScript.pm")
COUNTS = re.compile(rb"TOTAL TESTS=(\d+),\s+PASS=(\d+),\s+FAIL=(\d+),\s+RUNNING=(\d+)")


def run(worker, packet, root, helpers=()):
    incoming = root / "input"
    returned = root / "output"
    incoming.mkdir(parents=True)
    returned.mkdir()
    (incoming / "inputs.tar").write_bytes(packet)
    (incoming / "skip.txt").write_text(f"# This copy deliberately omits one selected case.\n\n{SKIPPED}.c\n")
    mounts = [(incoming, "/cti-input", True), (returned, "/cti-output", False)]
    mounts.extend((ROOT / path, "/opt/cti/" + path, True) for path in helpers)
    command = STOCK.replace('-f /tmp/opencti/input/run.opt', '-f /tmp/opencti/input/run.opt -skip /cti-input/skip.txt')
    assert command != STOCK
    code, log, state = worker.run(uuid4().hex, "tm-helper-parity",
                                  ["/bin/bash", "-euo", "pipefail", "-c", command], mounts, timeout=60)
    assert code == 0 and state == "exited", (code, state, log.decode(errors="replace"))
    files = {name.split("tm-work/", 1)[1]: data
             for name, data in archive_files((returned / "results.tar").read_bytes()).items()
             if "tm-work/" in name}
    verdicts = {name: data.strip().decode() for name, data in files.items() if name.endswith(".result")}
    counts = [int(count) for count in COUNTS.findall((returned / "summary.log").read_bytes())[-1]]
    assert verdicts == {CASE + ".result": "SuccessExec"} and counts == [1, 1, 0, 0], (verdicts, counts)
    return {"verdicts": verdicts, "summary_counts": counts, "output_sha256": sha256(files[CASE + ".out"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="opencti:phase0-legacy-ft01-ft03")
    args = parser.parse_args()
    tools = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    entries = tools["packet"](revision)
    packet = pack({key: entry for key, entry in entries.items() if key != "regression-suite.json"})
    image, platform = tools["inspect"](args.image)
    worker = DockerWorker(image, platform=platform)
    storage = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with TemporaryDirectory(prefix="opencti-tm-campaign-", dir=storage) as directory:
        root = Path(directory).resolve()
        original = run(worker, packet, root / "stock")
        migrated = run(worker, packet, root / "python", HELPERS)
        assert original == migrated, (original, migrated)
        unit, stem = CASE.rsplit("/", 1)
        master = entries[f"groups/{unit}/Masters/{stem}.out"].data
        assert migrated["output_sha256"] == sha256(master)
    print(json.dumps({"platform": platform, "skipped": SKIPPED + ".c", **migrated}, indent=2))


if __name__ == "__main__":
    main()
