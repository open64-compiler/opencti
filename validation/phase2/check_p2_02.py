"""Run the P2-02 snapshot, backup, baseline approval, and case-identity controls."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import secrets
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.docker_jobs import ACTIVE
from cti.snapshots import Entry, INPUT_ROOT, pack
from cti.store import Store
from cti.test_manager import DEFAULT_OPTIONS
from validation.phase1.acceptance import read_json, service
from validation.phase2.check_p2_01 import request

TESTS = ("Regression/Snapshot/probe.c", "Regression/Snapshot/probe.C")
IMAGE_MISSING = "sha256:" + "0" * 64
MASTER = "groups/Regression/Snapshot/Masters/probe.out"
NEW_MASTER = b"C B edited changed work-B\n"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def write_inputs(path, changed=False):
    version = "B" if changed else "A"
    header = "edited" if changed else "dirty"
    template = f"""\
#include <stdio.h>
#include <unistd.h>
#include "{INPUT_ROOT}/dependencies/shared.h"
#include "{INPUT_ROOT}/dependencies/shared.H"
int main(void) {{
    char word[64];
    FILE *input = fopen("{INPUT_ROOT}/initial-work/seed.txt", "r+");
    if (!input || fscanf(input, "%63s", word) != 1) return 7;
    if (fseek(input, 0, SEEK_END) || fputs(" changed by this attempt", input) < 0) return 8;
    fclose(input);
    sleep(3);
    printf("%s %s %s %s %s\\n", CASE, SOURCE_REVISION, SHARED, UPPER, word);
    return 0;
}}
"""
    entries = {
        "groups/Regression/tmconfig": Entry(0o644, b"CHILDREN=Snapshot\n"
                                                  b"UNIT_DRIVER=regression.pl\n"
                                                  b"TIME_LIMIT=1\n"
                                                  b"MASTER_FILE_PATH=../Masters\n"
                                                  b"RUN_TESTS_CHECK_EXIT=true\n"
                                                  b"RUN_TESTS_PAD_OUTPUT=false\n"
                                                  b"RUN_TESTS_CHECK_CORE=false\n"
                                                  b"OUTPUT_COMPARE=true\n"),
        MASTER: Entry(0o644, NEW_MASTER if changed else b"expected A\n"),
        "run.opt": Entry(0o644, DEFAULT_OPTIONS.encode()),
        "dependencies/shared.h": Entry(0o444, f'#define SHARED "{header}"\n'.encode()),
        "dependencies/shared.H": Entry(0o444, f'#define UPPER "{"changed" if changed else "shared"}"\n'.encode()),
        "initial-work/seed.txt": Entry(0o644, f"work-{version}\n".encode()),
        "source.patch": Entry(0o644, f"--- a/shared.h\n+++ b/shared.h\n@@ -1 +1 @@\n"
                                     f'-#define SHARED "clean"\n+#define SHARED "{header}"\n'.encode()),
    }
    for test, language in zip(TESTS, ("C", "C++")):
        unit, filename = test.rsplit("/", 1)
        definitions = f'#define CASE "{language}"\n#define SOURCE_REVISION "{version}"\n'
        entries[f"groups/{unit}/Src/{filename}"] = Entry(0o644, (definitions + template).encode())
    path.write_bytes(pack(entries))
    return entries


def config(path, image, archive, master):
    token = secrets.token_urlsafe(32)
    path.touch(mode=0o600)
    path.write_text(json.dumps({"image_id": image, "client_token": token,
                                "inputs_archive": str(archive),
                                "approved_masters": {test: digest(master) for test in TESTS}}))
    return {"Authorization": "Bearer " + token}


def post(url, path, body, headers):
    status, result = request(url, "POST", path, body, headers)
    require(status == 200, f"POST {path}: {result}")
    return result["data"]


def start(url, plan, headers, key):
    return post(url, f"/v1/run-plans/{plan['id']}/submissions", {"submission_key": key}, headers)


def finish(url, job):
    deadline = time.monotonic() + 55
    while job["state"] in ACTIVE and time.monotonic() < deadline:
        time.sleep(0.15)
        job = read_json(url, f"/v1/jobs/{job['id']}")
    require(job["state"] == "completed", f"Unexpected job state: {job}")
    run = read_json(url, f"/v1/runs/{job['run_id']}")
    attempt = read_json(url, f"/v1/attempts/{job['attempt_id']}")
    baseline = read_json(url, f"/v1/attempts/{job['attempt_id']}/baseline")
    artifacts = read_json(url, f"/v1/attempts/{job['attempt_id']}/artifacts")
    return {"job": job, "run": run, "attempt": attempt, "baseline": baseline, "artifacts": artifacts}


def run(output, image):
    archive = output / "inputs.tar"
    original = write_inputs(archive)
    store = Store.create(output / "original")
    original_config = output / "original.json"
    headers = config(original_config, image, archive, original[MASTER].data)
    with service(store, docker_config=original_config) as url:
        plans = [post(url, "/v1/run-plans", {"test": test}, headers) for test in TESTS]
        packet = plans[0]["input_sha256"]
        require(plans[1]["input_sha256"] == packet, "identical input bytes must share one packet")
        require(plans[0]["id"] != plans[1]["id"], "case-distinct test plans must have distinct identities")
        snapshot = read_json(url, f"/v1/run-plans/{plans[0]['id']}/snapshot")
        paths = {entry["path"]: entry["sha256"] for entry in snapshot["entries"]}
        require(paths["dependencies/shared.h"] != paths["dependencies/shared.H"], "dependency case was lost")
        require(paths["source.patch"] == digest(original["source.patch"].data), "dirty patch was lost")
        write_inputs(archive, changed=True)
        status, error = request(url, "POST", "/v1/run-plans", {"test": TESTS[0]}, headers)
        require(status == 503 and error["error"]["code"] == "baseline_not_approved", "changed master bypassed approval")
        store.checkpoint()
        store.export(output / "backup")
    moved = output / "moved-inputs.tar"
    archive.rename(moved)
    # Both restored controllers have the same packets and separate writable work.
    left = Store(shutil.copytree(output / "backup", output / "restored-c"))
    right = Store(shutil.copytree(output / "backup", output / "restored-cxx"))
    left.recover()
    right.recover()
    recovery_config = output / "recovery.json"
    recovery_headers = config(recovery_config, IMAGE_MISSING, archive, NEW_MASTER)
    with service(left, docker_config=recovery_config) as first, service(right, docker_config=recovery_config) as second:
        jobs = [start(url, plan, recovery_headers, f"restored-{index}")
                for index, (url, plan) in enumerate(zip((first, second), plans))]
        overlap = all(read_json(url, f"/v1/jobs/{job['id']}")["state"] in {"pending", "running"}
                      for url, job in zip((first, second), jobs))
        require(overlap, "the two independent restore jobs did not overlap")
        results = [finish(url, job) for url, job in zip((first, second), jobs)]
    for index, (result, store, expected) in enumerate(zip(
        results, (left, right), (b"C A dirty shared work-A\n", b"C++ A dirty shared work-A\n"),
    )):
        require(result["attempt"]["test"] == TESTS[index], "wrong case identity")
        require(result["job"]["result_tag"] == "DiffPgmOut", "original mismatch was not reproduced")
        artifacts = {entry["path"]: entry["sha256"] for entry in result["artifacts"]["entries"]}
        require(store.read_object(artifacts["actual.out"]) == expected, "snapshot dependency or private work changed")
        require(store.read_object(artifacts["expected.out"]) == original[MASTER].data, "original master changed")

    # An owner-approved master digest leads to a new plan and a new baseline.
    next_config = output / "promoted.json"
    next_headers = config(next_config, image, moved, NEW_MASTER)
    with service(left, docker_config=next_config) as url:
        promoted = post(url, "/v1/run-plans", {"test": TESTS[0]}, next_headers)
        require(promoted["baseline_sha256"] != plans[0]["baseline_sha256"], "new master reused the original digest")
        result = finish(url, start(url, promoted, next_headers, "approved-master"))
        require(result["job"]["result_tag"] == "SuccessExec", "new approved master did not match the new run")
        previous = read_json(url, f"/v1/attempts/{jobs[0]['attempt_id']}/baseline")
        require(previous != result["baseline"], "promotion rewrote the previous attempt's baseline")
    return {"snapshot": snapshot, "retained_runs": results, "promoted_run": result,
            "changed_master_blocked": True, "source_archive_relocated": True,
            "restored_from_export": True, "missing_configured_image_did_not_replace_pin": True,
            "overlapping_runs_observed": overlap}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep validation state outside the checkout")
    output.mkdir(mode=0o700)
    receipt = run(output, args.image)
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
