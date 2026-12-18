"""Qualify the Classic details to native rerun handoff in an isolated store."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.catalog import Catalog
from cti.classic_details import case_id, export_cases
from cti.classic_refresh import initialize, refresh_snapshot
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import archive_entries
from cti.store import Store, sha256
from tools.cti_session.dashboard import Registry, parse_link
from tools.cti_session.portable import unpack_bundle

PROGRESS = runpy.run_path(str(ROOT / "validation/run-progress/check.py"))
UNIT = PROGRESS["UNIT"]
TEST = UNIT + "/a_failure.c"


def classic_fixture(root, packet, actual=None, *, filtered_control=False):
    classic, archive = root / "classic", root / "archive"
    options_root = classic / "options"
    options_root.mkdir(parents=True)
    options = options_root / "regression.opt"
    options.write_bytes(packet["run.opt"].data)
    rows, ids = [], []
    master = packet[f"groups/{UNIT}/Masters/a_failure.out"].data
    source = packet[f"groups/{UNIT}/Src/a_failure.c"].data
    fixtures = [("matching", master, actual), ("different-master", b"different approved output\n", actual)]
    if actual is not None:
        fixtures.append(("different-actual", master, b"unrelated Classic output\n"))
    if filtered_control:
        fixtures.append(("filtered-control", master, actual))
    for name, baseline, observed in fixtures:
        base = classic / name
        sources = base / "src"
        sources.mkdir(parents=True)
        (sources / "a_failure.c").write_bytes(source)
        (sources / "baseline").write_bytes(baseline)
        work = base / "work"
        unit = work / UNIT
        unit.mkdir(parents=True)
        (work / "TMEnv").write_text('export EXT_TO_FE="c:cc"\n')
        (unit / "a_failure.c").symlink_to(sources / "a_failure.c")
        (unit / "a_failure.out.master").symlink_to(sources / "baseline")
        if observed is not None:
            (unit / "a_failure.out").write_bytes(observed)
        (unit / "a_failure.out.diff").write_text("< actual\n> original baseline\n")
        log_template = base / "DAY" / "summary.log"
        log = base / "fri" / "summary.log"
        log.parent.mkdir()
        log.write_text(f"# TEST_WORK_DIR --> {work}\n# OPTIONS_FILE --> {options}\n# END OF HEADER\n"
                       "# TOTAL TESTS=1,  PASS=0,  FAIL=1,  RUNNING=0\n"
                       f"# Total Number of OUTPUT DIFFERENCE FAILURES = 1\n{TEST}\n# End Time was Friday\n")
        rows.append({"options": str(options), "view": name, "log": str(log_template), "days": ["fri"]})
        ids.append(case_id(str(log), sha256(log.read_bytes()), TEST))
    definition = root / "definition.json"
    definition.write_text(json.dumps({"schema": "opencti.classic-definition/v1", "rows": rows}))
    schedule, failures = root / "schedule.json", root / "failures.json"
    definition, snapshot = initialize(definition, root, ROOT / "conf/TestResultTypes.conf")
    assert refresh_snapshot(snapshot, (classic,)) == {"logs_with_evidence": len(fixtures), "failure_rows": len(fixtures)}
    schedule.write_text(json.dumps(definition))
    failures.write_text(json.dumps(snapshot))
    assert export_cases(schedule, failures, archive, (classic,), (), ("fri",), (TEST,))["captured"] == len(fixtures)
    shutil.rmtree(classic)
    return schedule, failures, archive, ids, master


def main():
    class_image = os.environ.get("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", class_image], text=True,
    ).split()
    assert platform == "linux/arm64"
    env = dict(os.environ)
    chrome = PROGRESS["DEFAULT_CHROME"]
    if Path(chrome).is_file():
        env.setdefault("CTI_CHROME_PATH", chrome)
    assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium browser"
    with TemporaryDirectory(prefix="opencti-classic-rerun-", dir="/private/tmp" if Path("/private/tmp").is_dir() else None) as directory:
        root = Path(directory).resolve()
        store = Store.create(root / "state")
        inputs = PROGRESS["packet"]()
        plan = resolve_plan(store, inputs, image, late=("TESTS=a_failure.c",), native_only=True)
        original, = execute(store, prepare(store, plan["id"])["run_key"])["attempts"]
        assert original["tag"] == "DiffPgmOut"
        before = Catalog(store)
        first_manifest = before.manifests[original["id"]]
        schedule, failures, archive, (matching, different), master = classic_fixture(root, archive_entries(inputs))
        saved = {file: file.read_bytes() for file in archive.rglob("*") if file.is_file()}
        record = json.loads((archive / "cases" / (matching + ".json")).read_bytes())
        site = "https://classic.example.test/CTI"
        registry = Registry(root / "registry")
        _, raw = before.replay.bundle(original["id"], before.portable[original["id"]])
        with unpack_bundle(raw) as spec:
            shutil.copytree(spec.parent, root / "registered")
        registration = registry.register(SimpleNamespace(
            capture=None, spec=root / "registered/session.json", session_state=root / "sessions", label=None,
            log=record["log"], log_sha256=record["log_sha256"], test=TEST, dashboard_url=site,
            inspection_only=False, image_archive=None))
        catalog = root / "links.json"
        catalog.write_text(json.dumps(registry.public()))
        registers = {
            "classic_link_origin": site, "classic_failure_links": catalog,
            "classic_schedules": (f"demo={schedule}",),
            "classic_failures": (f"demo={failures}",),
            "classic_details": (f"demo={archive}",),
            "classic_rerun": (f"demo={matching}={original['id']}", f"demo={different}={original['id']}"),
        }
        bundle = root / "private.zip"
        server = make_server(0, store.root, enable_launcher=True, **registers)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            output = json.loads(subprocess.check_output(
                ["node", str(HERE / "browser.cjs"), origin, matching, different, original["id"], sha256(master), str(bundle)],
                cwd=ROOT, env=env, text=True, timeout=115,
            ))
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        link = parse_link(output.pop("terminal"))
        assert link == registration["id"]
        bound = registry.validate(registry.get(link))
        with unpack_bundle(bundle) as spec:
            assert bound["attempt_id"] == json.loads(spec.read_bytes())["attempt_id"] == original["id"]
        output["react_terminal_registration_verified"] = True
        cli = [ROOT / "tools/cti-session", "--state-dir", root / "sessions"]
        session = json.loads(subprocess.check_output([*cli, "open", "--bundle", bundle, "--json", "--no-attach"],
                                                     cwd=ROOT, env=env, timeout=90))
        sid = session["session_id"]
        try:
            assert session["readiness"]["replay_ready"]
            phases = {phase: subprocess.run([*cli, "phase", sid, phase], cwd=ROOT, env=env, timeout=60,
                                             capture_output=True).returncode for phase in ("compile", "run", "compare")}
            assert phases == {"compile": 0, "run": 0, "compare": 1}, phases
        finally:
            subprocess.run([*cli, "remove", sid], cwd=ROOT, env=env, check=True, capture_output=True)
        after = Catalog(store)
        child, = [value for value in after.items["attempt"].values()
                  if value.get("rerun_of_attempt") == original["id"]]
        assert child["status"] == "failed" and child["raw_tag"] == "DiffPgmOut"
        assert after.items["run"][child["run_id"]]["rerun_of"] == before.items["attempt"][original["id"]]["run_id"]
        assert child["baseline_id"] == "native-master:" + sha256(master)
        assert after.manifests[original["id"]] == first_manifest
        assert all(file.read_bytes() == raw for file, raw in saved.items())
        print(json.dumps({**output, "react_private_bundle_replay": phases, "platform": platform,
                          "compared_against_original_output": True,
                          "new_attempt_links_to_native_parent": True, "original_evidence_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
