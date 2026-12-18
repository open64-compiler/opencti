"""Compare Classic grouping and launch a bound campaign in isolated Docker."""

from collections import Counter
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.catalog import Catalog
from cti.config import ResourcePolicy
from cti.native_catalog import pin_plan, resolve_plan, retained_plan
from cti.serve import make_server
from cti.store import Store
from cti.test_launcher import TestLauncher

DETAILS = runpy.run_path(str(ROOT / "validation/classic-details/check.py"))
CUTOVER = runpy.run_path(str(ROOT / "validation/cutover/check_local.py"))
REFERENCE = DETAILS["REFERENCE"]
GROUPING_REFERENCE = "b97e255c5dc6db646eadbf06b37ecb17e2ff37d1"


def grouping_fixture(root, schedule, failures):
    schedule_data = json.loads(schedule.read_bytes())
    failure_data = json.loads(failures.read_bytes())
    report = []
    for index, (row, bucket) in enumerate(zip(schedule_data["rows"], failure_data["buckets"])):
        option = f"fixture-{index}.opt"
        row["options"] = str(root / option)
        bucket["options"] = row["options"]
        report.append(f"{option}, {row['view']}")
        for item in bucket["known"]:
            item["comment"] = "Synthetic compiler diagnostic"
            report.append(f"    {item['code']} --- {item['test']} --- {item['comment']}")
    schedule.write_text(json.dumps(schedule_data))
    failures.write_text(json.dumps(failure_data))
    original = root / "known.txt"
    original.write_text("\n".join(report) + "\n")
    # Only the two known historical helpers and synthetic option filenames.
    # The grouped script creates and deletes files in its working directory.
    base = root / "oracle"
    base.mkdir()
    for helper in ("awk_show_failures.sh", "awk_show_failures_group.sh"):
        (base / helper).write_bytes(subprocess.check_output(
            ["git", "show", f"{GROUPING_REFERENCE}:www/cgi-bin/{helper}"], cwd=ROOT))
    all_options = subprocess.check_output(["/bin/sh", str(base / "awk_show_failures.sh"), str(original)], cwd=root, text=True)
    by_option = subprocess.check_output(["/bin/sh", str(base / "awk_show_failures_group.sh"), str(original)], cwd=root, text=True)
    counts = Counter()
    for line in all_options.splitlines():
        count, code, comment = line.split(maxsplit=2)
        counts[code, comment] = int(count)
    assert counts == {("CF", "Synthetic compiler diagnostic"): 2}, all_options
    assert by_option.count("1 CF    Synthetic compiler diagnostic") == 2, by_option
    (root / "expected-groups.txt").write_text(all_options + by_option)


def read_plan(root, store):
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}",
                                     "opencti:cutover-local"], text=True).strip()
    platform = subprocess.check_output(["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"],
                                        text=True).strip()
    case, packet = CUTOVER["capture_application"](root / "app")
    resources = {"platform": platform, "cpus": 1, "memory_mib": 768, "pids": 128, "timeout_seconds": 90,
                 "tmpfs_mib": 96, "file_mib": 16, "capture_mib": 12, "phase_timeout_seconds": 45}
    approved = resolve_plan(store, packet, image, resource_profile=resources, resource_policy=ResourcePolicy({}))
    alternative = {key: value for key, value in approved.items() if key != "id"}
    alternative["resources"] = {**resources, "capture_mib": 10}
    assert pin_plan(store, packet, alternative)["id"] != approved["id"]
    return case, approved


def main():
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="opencti-classic-actions-") as directory:
        root = Path(directory).resolve()
        env = {**os.environ, "CTI_HOME": str(root / "site"), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
               "CT": "/usr/bin/true", "CAT": "/bin/cat", "CTI_SHELL": "/bin/sh", "REPOSITORY_TYPE": "SVN"}
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            env.setdefault("CTI_CHROME_PATH", chrome)
        assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to a Chromium executable"
        schedule, failures, _, _, _, _ = DETAILS["fixture"](root, env, epoch)
        grouping_fixture(root, schedule, failures)
        shutil.rmtree(root / "cases/cache")
        (root / "cases/reference.sched").unlink()
        store = Store.create(root / "state")
        case, plan = read_plan(root, store)
        server = make_server(0, store.root, enable_launcher=True,
                             classic_schedules=(f"demo={schedule}",), classic_failures=(f"demo={failures}",),
                             classic_launch=(f"demo={plan['id']}",))
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with patch("cti.classic_schedules.time", return_value=epoch), patch("cti.classic_failures.time", return_value=epoch):
                result = subprocess.run(["node", str(HERE / "browser.cjs"),
                                         f"http://127.0.0.1:{server.server_address[1]}", case, plan["id"],
                                         str(root / "expected-groups.txt")],
                                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=125)
            assert result.returncode == 0, result.stdout + result.stderr
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        records = store.records()
        ticket, = [ticket for _, ticket in TestLauncher.tickets(records)]
        job, = ticket["jobs"]
        derived = retained_plan(store, job["plan_id"])
        assert derived["launch_parent_plan"] == plan["id"] and derived["resources"] == plan["resources"]
        assert retained_plan(store, plan["id"]) == plan
        attempt, files = CUTOVER["attempt"](Catalog(store), job["run_id"])
        assert attempt["status"] == "passed" and store.read_object(files["size.txt"]).strip() == b"9437184"
        print(json.dumps({**json.loads(result.stdout), "platform": plan["platform"],
                          "legacy_bucket_counts_matched": True, "native_binding_pins_approved_plan": True,
                          "preserved_original_plan": True, "retained_application_artifact_bytes": 9437184}, indent=2))


if __name__ == "__main__":
    main()
