"""Run the Classic and native filter chains and review only their final output."""

import json
import os
from pathlib import Path
import runpy
from secrets import token_urlsafe
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.adoption import Adoption, git
from cti.api import APIError
from cti.catalog import Catalog
from cti.classic_details import case_id, export_cases
from cti.classic_refresh import initialize, refresh_snapshot
from cti.config import ResourcePolicy
from cti.native_catalog import resolve_plan
from cti.serve import make_server
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical, sha256

SINGLE = runpy.run_path(str(ROOT / "validation/classic-baseline-promotion/check.py"))
UNIT, PROGRESS = SINGLE["UNIT"], SINGLE["PROGRESS"]
TEST = UNIT + "/a_failure.c"
STEM = "a_failure"
MASTER = f"groups/{UNIT}/Masters/{STEM}.out"
FILTERS = {"fixture-stage-one.sh": b"#!/bin/sh\nexec sed 's/^actual$/intermediate/' \"$1\"\n",
           "fixture-stage-two.sh": b"#!/bin/sh\nexec sed 's/^intermediate$/final-filtered/' \"$1\"\n"}
BEFORE, RAW, INTERMEDIATE, FINAL = b"original baseline\n", b"actual\n", b"intermediate\n", b"final-filtered\n"


def packet_entries():
    entries = archive_entries(PROGRESS["packet"]())
    manifest = json.loads(entries["regression-suite.json"].data)
    manifest["cases"][STEM + ".c"]["output_filters"] = list(FILTERS)
    entries["regression-suite.json"] = Entry(0o644, canonical(manifest))
    for name, content in FILTERS.items():
        entries[f"groups/{UNIT}/Src/{name}"] = Entry(0o755, content)
    return entries


def run_classic(root, entries):
    fixture, results = root / "classic-inputs", root / "classic-results"
    fixture.mkdir()
    results.mkdir()
    for name, entry in entries.items():
        if name.startswith("groups/"):
            path = fixture / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(entry.data)
            path.chmod(entry.mode)
    base_options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text().splitlines()
    options = [line for line in base_options if not line.startswith("export SELECTIONS=")]
    options.extend([f"export SELECTIONS={UNIT}", f"export TESTS={STEM}.c",
                    'export OUTPUT_FILTERS="' + " ".join(FILTERS) + '"',
                    "export RUN_TESTS_PAD_OUTPUT=false", "export RUN_TESTS_CHECK_EXIT=true",
                    'export MASTER_FILE_PATH="../Masters"'])
    (fixture / "run.opt").write_text("\n".join(options) + "\n")
    command = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
               "--tmpfs", "/tmp:rw,exec,nosuid", "--cap-drop", "ALL", "--workdir", "/results",
               "--platform", "linux/arm64",
               "--mount", f"type=bind,source={fixture},target=/fixtures,readonly",
               "--mount", f"type=bind,source={results},target=/results"]
    for name in FILTERS:
        command.extend(["--mount", f"type=bind,source={fixture}/groups/{UNIT}/Src/{name},"
                        f"target=/opt/cti/Scripts/utils/{name},readonly"])
    command.extend([os.environ.get("CTI_CLASSIC_FILTER_IMAGE", "opencti:phase0-legacy-ft01-ft03"),
                    "/bin/bash", "-ec", "mkdir -p /tmp/dTM; "
                    "/usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail -f /fixtures/run.opt "
                    "-w /results/work -l /results/summary.log run"])
    result = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    output = results / "work" / UNIT
    assert (output / f"{STEM}.result").read_text().strip() == "DiffPgmOut", result.stdout + result.stderr
    assert (output / f"{STEM}.raw.out").read_bytes() == RAW
    assert (output / f"{STEM}.out.filt.1").read_bytes() == INTERMEDIATE
    assert (output / f"{STEM}.out").read_bytes() == FINAL
    return fixture, results


def archive_classic(root, fixture, results):
    classic, archive = root / "archive-inputs", root / "archive"
    classic.mkdir()
    options = classic / "run.opt"
    shutil.copyfile(fixture / "run.opt", options)
    original_work = results / "work" / UNIT
    original_log = (results / "summary.log").read_bytes()
    variants = {"matching": FINAL, "raw": RAW, "intermediate": INTERMEDIATE, "missing": None,
                "missing-script": FINAL, "custom-comparator": FINAL, "wrong-filter-order": FINAL,
                "wrong-final-stage": FINAL, "native-filter-failed": FINAL}
    rows, cases = [], {}
    compare_script = (original_work / f"{STEM}.compare-out.sh").read_bytes()
    for key, actual in variants.items():
        base = classic / key
        originals = base / "sources"
        originals.mkdir(parents=True)
        shutil.copyfile(fixture / f"groups/{UNIT}/Src/{STEM}.c", originals / f"{STEM}.c")
        shutil.copyfile(fixture / MASTER, originals / "master")
        work = base / "work"
        unit = work / UNIT
        unit.mkdir(parents=True)
        shutil.copyfile(results / "work/TMEnv", work / "TMEnv")
        (unit / f"{STEM}.c").symlink_to(originals / f"{STEM}.c")
        (unit / f"{STEM}.out.master").symlink_to(originals / "master")
        shutil.copyfile(original_work / f"{STEM}.raw.out", unit / f"{STEM}.raw.out")
        if key != "missing-script":
            script = compare_script
            if key == "custom-comparator":
                assert b"outDiff.pl" in script
                script = script.replace(b"outDiff.pl", b"fixture-custom")
            if key == "wrong-filter-order":
                one, two = (name.encode() for name in FILTERS)
                script = script.replace(one, b"TEMP_FIXTURE_FILTER").replace(two, one).replace(b"TEMP_FIXTURE_FILTER", two)
            if key == "wrong-final-stage":
                script = script.replace(b"/mv -f a_failure.out.filt.2 a_failure.out",
                                        b"/mv -f a_failure.out.filt.1 a_failure.out")
            if key in {"custom-comparator", "wrong-filter-order", "wrong-final-stage"}:
                assert script != compare_script, key
            (unit / f"{STEM}.compare-out.sh").write_bytes(script)
        if actual is not None:
            (unit / f"{STEM}.out").write_bytes(actual)
        log = base / "fri" / "summary.log"
        log.parent.mkdir()
        normalized = original_log.replace(b"/results/work", os.fsencode(work)).replace(
            b"/fixtures/run.opt", os.fsencode(options))
        log.write_bytes(normalized)
        cases[key] = case_id(str(log), sha256(normalized), TEST)
        rows.append({"options": str(options), "view": key, "days": ["fri"],
                     "log": str(base / "DAY/summary.log")})
    definition = root / "definition.json"
    definition.write_bytes(canonical({"schema": "opencti.classic-definition/v1", "rows": rows}))
    schedule, snapshot = initialize(definition, root, ROOT / "conf/TestResultTypes.conf")
    assert refresh_snapshot(snapshot, (classic,)) == {"logs_with_evidence": len(cases), "failure_rows": len(cases)}
    schedule_path, failure_path = root / "schedule.json", root / "failures.json"
    schedule_path.write_bytes(canonical(schedule))
    failure_path.write_bytes(canonical(snapshot))
    assert export_cases(schedule_path, failure_path, archive, (classic,), (), ("fri",))["captured"] == len(cases)
    shutil.rmtree(classic)
    shutil.rmtree(results)
    shutil.rmtree(fixture)
    return schedule_path, failure_path, archive, cases


def resolve(store, image, entries, generation=None):
    return resolve_plan(store, pack(entries), image, late=(f"TESTS={STEM}.c",), native_only=True,
                        generation=generation, resource_policy=ResourcePolicy({}))


def browser(server, env, cases, state, checkout_filter):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        result = subprocess.run(["node", str(HERE / "browser.cjs"), origin, str(state), json.dumps(cases),
                                 str(checkout_filter), sha256(BEFORE), sha256(FINAL)], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=75)
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout)
    finally:
        server.shutdown()
        thread.join()


def main():
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}",
         os.environ.get("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")], text=True,
    ).split()
    assert platform == "linux/arm64"
    env = dict(os.environ)
    if Path(PROGRESS["DEFAULT_CHROME"]).is_file():
        env.setdefault("CTI_CHROME_PATH", PROGRESS["DEFAULT_CHROME"])
    assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium browser"
    with TemporaryDirectory(prefix="opencti-filtered-promotion-") as tmp:
        root = Path(tmp).resolve()
        entries = packet_entries()
        fixture, results = run_classic(root, entries)
        schedule, failures, archive, cases = archive_classic(root, fixture, results)
        archive_snapshot = {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()}
        checkout = SINGLE["repository"](root, entries)
        state, drafts, config = root / "adoption", root / "drafts", root / "adoption.json"
        drafts.mkdir(mode=0o700)
        atomic_write(config, canonical({"checkout": str(checkout), "state": str(state), "drafts": str(drafts),
                                        "client_token": token_urlsafe(32)}), mode=0o600)
        service = Adoption(checkout, state, drafts)
        revision = service.head()
        store = Store.create(root / "store")
        original_plan = resolve(store, image, entries)
        original = SINGLE["attempt"](store, original_plan, "original")
        assert original["tag"] == "DiffPgmOut"
        second_filter = f"groups/{UNIT}/Src/" + list(FILTERS)[-1]
        broken = {**entries, second_filter: Entry(0o755, b"#!/bin/sh\nexit 7\n")}
        failed_control = SINGLE["attempt"](store, resolve(store, image, broken), "failed-filter")
        assert failed_control["tag"] == "FilterInternalError"
        first_manifest = Catalog(store).manifests[original["id"]]
        artifacts = {row["path"]: row["sha256"] for row in first_manifest["entries"]}
        assert store.read_object(artifacts[f"{STEM}.out"]) == RAW
        assert store.read_object(artifacts[f"{STEM}.out.filter-1"]) == INTERMEDIATE
        assert store.read_object(artifacts[f"{STEM}.out.filter-2"]) == FINAL
        bindings = tuple(f"demo={identifier}={failed_control['id'] if name == 'native-filter-failed' else original['id']}"
                         for name, identifier in cases.items())
        registers = {"enable_launcher": True, "adoption_config": config, "enable_classic_promotion": True,
                     "classic_schedules": (f"demo={schedule}",), "classic_failures": (f"demo={failures}",),
                     "classic_details": (f"demo={archive}",), "classic_rerun": bindings}
        before_head = (store.root / "head.json").read_bytes()
        with make_server(0, store.root, **registers) as server:
            reply = browser(server, env, cases, state, checkout / ("cti_" + second_filter))
        assert (store.root / "head.json").read_bytes() == before_head
        plan_id = reply.pop("plan")
        assert (service.select(plan_id) / ("cti_" + MASTER)).read_bytes() == FINAL
        assert (checkout / ("cti_" + MASTER)).read_bytes() == BEFORE
        assert service.head() == revision and not git(checkout, "status", "--porcelain")
        reordered = json.loads(entries["regression-suite.json"].data)
        reordered["cases"][STEM + ".c"]["output_filters"].reverse()
        wrong_mode = {**entries, second_filter: Entry(0o644, entries[second_filter].data)}
        wrong_order = {**entries, "regression-suite.json": Entry(0o644, canonical(reordered))}
        for changed in (broken, wrong_mode, wrong_order):
            try:
                resolve(store, image, changed, (service, plan_id))
            except APIError as error:
                assert error.code == "precondition_changed"
            else:
                raise AssertionError("A different filter chain was allowed to use the staged baseline")
        promoted_plan = resolve(store, image, entries, (service, plan_id))
        promoted = SINGLE["attempt"](store, promoted_plan, "promoted")
        reopened = SINGLE["attempt"](store, original_plan, "reopened", rerun_of="original")
        assert promoted["tag"] == "SuccessExec" and reopened["tag"] == "DiffPgmOut"
        current = Catalog(store)
        assert current.manifests[original["id"]] == first_manifest
        assert all(path.read_bytes() == content for path, content in archive_snapshot.items())
        for attempt, expected in ((original, BEFORE), (reopened, BEFORE), (promoted, FINAL)):
            assert current.items["attempt"][attempt["id"]]["baseline_id"] == "native-master:" + sha256(expected)
        print(json.dumps({**reply, "platform": platform, "classic_filter_chain_used_final_output": True,
                          "native_filter_chain_used_final_output": True, "new_plan_passed": True,
                          "original_plan_reproduced_failure": True, "original_evidence_unchanged": True,
                          "future_packet_filter_edit_mode_and_reordering_rejected": True,
                          "active_checkout_unchanged": True}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
