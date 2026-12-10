"""Exercise an interrupted multi-case promotion and independent old/new Docker runs."""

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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.adoption import Adoption, git
from cti.api import APIError
from cti.catalog import Catalog
from cti.classic_details import case_id, export_cases
from cti.classic_refresh import initialize, refresh_snapshot
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store, atomic_write, canonical, sha256

SINGLE = runpy.run_path(str(ROOT / "validation/classic-baseline-promotion/check.py"))
SELECTED = ("Regression/BatchA/a.c", "Regression/BatchB/b.c")
INVALID = "Regression/BatchB/c.c"
OUTPUTS = {test: (f"original {letter}\n".encode(), f"observed {letter}\n".encode())
           for test, letter in zip((*SELECTED, INVALID), "abc")}


def paths(test):
    unit, name = test.rsplit("/", 1)
    return f"groups/{unit}/Src/{name}", f"groups/{unit}/Masters/{Path(name).stem}.out"


def entries_for_suite():
    entries = {"groups/Regression/tmconfig": Entry(0o644, b"CHILDREN=BatchA BatchB\nUNIT_DRIVER=regression.pl\n")}
    for test, (old, new) in OUTPUTS.items():
        source, master = paths(test)
        code = f'#include <stdio.h>\nint main(void) {{ puts({json.dumps(new.decode().strip())}); return 0; }}\n'
        entries[source] = Entry(0o644, code.encode())
        entries[master] = Entry(0o644, old)
    return entries


def packet(entries, unit):
    names = [Path(test).name for test in OUTPUTS if test.rsplit("/", 1)[0] == unit]
    options = (f'export SELECTIONS={unit}\nexport TESTS="{" ".join(names)}"\nexport DATA_MODE=\n'
               'export DATA_MODE_CHECK=false\nexport CC=/usr/bin/gcc\nexport OPT_LEVEL=2\n'
               'export MASTER_FILE_PATH="../Masters"\nexport RUN_TESTS_CHECK_EXIT=true\n'
               'export RUN_TESTS_PAD_OUTPUT=false\n')
    manifest = {"schema": "opencti.regression-suite/v1", "unit": unit,
                "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
                "cases": {name: {"allow_overrides": True} for name in names}}
    return pack({**entries, "run.opt": Entry(0o644, options.encode()),
                 "regression-suite.json": Entry(0o644, canonical(manifest))})


def classic_archive(root, entries):
    classic, archive = root / "classic", root / "archive"
    classic.mkdir()
    options = classic / "regression.opt"
    options.write_text("export CC=/usr/bin/gcc\n")
    rows, cases = [], {}
    for cohort, tests in (("primary", tuple(OUTPUTS)), ("other", SELECTED[:1])):
        base = classic / cohort
        work = base / "work"
        work.mkdir(parents=True)
        (work / "TMEnv").write_text('export EXT_TO_FE="c:cc"\n')
        for test in tests:
            unit, name = test.rsplit("/", 1)
            source, master = paths(test)
            stem = Path(name).stem
            originals = base / "inputs" / unit
            originals.mkdir(parents=True, exist_ok=True)
            (originals / name).write_bytes(entries[source].data)
            (originals / (stem + ".master")).write_bytes(entries[master].data)
            run_dir = work / unit
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / name).symlink_to(originals / name)
            (run_dir / (stem + ".out.master")).symlink_to(originals / (stem + ".master"))
            (run_dir / (stem + ".out")).write_bytes(OUTPUTS[test][1] if test != INVALID else b"wrong capture\n")
            (run_dir / (stem + ".out.diff")).write_text("< observed\n> original\n")
        log = base / "fri" / "summary.log"
        log.parent.mkdir()
        log.write_text(f"# TEST_WORK_DIR --> {work}\n# OPTIONS_FILE --> {options}\n# END OF HEADER\n"
                       f"# Total Number of OUTPUT DIFFERENCE FAILURES = {len(tests)}\n"
                       + "\n".join(tests) + "\n")
        digest = sha256(log.read_bytes())
        cases[cohort] = {test: case_id(str(log), digest, test) for test in tests}
        rows.append({"options": str(options), "view": cohort,
                     "log": str(base / "DAY" / "summary.log"), "days": ["fri"]})
    definition = root / "definition.json"
    definition.write_bytes(canonical({"schema": "opencti.classic-definition/v1", "rows": rows}))
    schedule, failure_data = initialize(definition, root, ROOT / "conf/TestResultTypes.conf")
    assert refresh_snapshot(failure_data, (classic,)) == {"logs_with_evidence": 2, "failure_rows": 4}
    schedule_file, failures = root / "schedule.json", root / "failures.json"
    schedule_file.write_bytes(canonical(schedule))
    failures.write_bytes(canonical(failure_data))
    assert export_cases(schedule_file, failures, archive, (classic,), (), ("fri",))["captured"] == 4
    shutil.rmtree(classic)
    return schedule_file, failures, archive, cases


def run_plans(store, image, entries, prefix, generation=None, originals=None):
    runs, retained = {}, {}
    for unit in ("Regression/BatchA", "Regression/BatchB"):
        key = prefix + "-" + Path(unit).name
        plan = (originals[unit][0] if originals else
                resolve_plan(store, packet(entries, unit), image, native_only=True, generation=generation))
        prepared = prepare(store, plan["id"], key, rerun_of=originals[unit][1] if originals else None)
        runs.update({attempt["test"]: attempt for attempt in execute(store, prepared["run_key"])["attempts"]})
        retained[unit] = (plan, key)
    return runs, retained


def browser(server, environment, cases, state, checkout):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        result = subprocess.run(["node", str(HERE / "browser.cjs"), origin, str(state), str(checkout),
                                 json.dumps(cases)], cwd=ROOT, env=environment, capture_output=True,
                                text=True, timeout=100)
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
    chrome = SINGLE["PROGRESS"]["DEFAULT_CHROME"]
    if Path(chrome).is_file():
        env.setdefault("CTI_CHROME_PATH", chrome)
    assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium browser"
    with TemporaryDirectory(prefix="opencti-classic-batch-") as directory:
        root = Path(directory).resolve()
        entries = entries_for_suite()
        checkout = SINGLE["repository"](root, entries)
        state, drafts, config = root / "adoption", root / "drafts", root / "config.json"
        drafts.mkdir(mode=0o700)
        atomic_write(config, canonical({"checkout": str(checkout), "state": str(state), "drafts": str(drafts),
                                        "client_token": token_urlsafe(32)}), mode=0o600)
        service = Adoption(checkout, state, drafts)
        revision = service.head()
        store = Store.create(root / "store")
        original, plans = run_plans(store, image, entries, "original")
        assert set(original) == set(OUTPUTS) and {item["tag"] for item in original.values()} == {"DiffPgmOut"}
        manifests = Catalog(store).manifests
        original_evidence = {item["id"]: manifests[item["id"]] for item in original.values()}
        schedule, failures, archive, cases = classic_archive(root, entries)
        archive_snapshot = {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()}
        bindings = tuple(f"demo={identifier}={original[test]['id']}" for cohort in cases.values()
                         for test, identifier in cohort.items())
        registers = {"enable_launcher": True, "adoption_config": config,
                     "classic_schedules": (f"demo={schedule}",), "classic_failures": (f"demo={failures}",),
                     "classic_details": (f"demo={archive}",), "classic_rerun": bindings}
        prior_head = (store.root / "head.json").read_bytes()
        interruptions = []

        def boundary(name):
            if name == "after_master" and not interruptions:
                interruptions.append(name)
                raise APIError(503, "fixture_interruption", "Simulated interruption while staging.")

        with make_server(0, store.root, enable_classic_promotion=True, **registers) as server:
            with patch("cti.adoption.boundary", side_effect=boundary):
                result = browser(server, env, cases, state, checkout)
        assert interruptions == ["after_master"]
        assert (store.root / "head.json").read_bytes() == prior_head
        plan_id = result.pop("plan")
        assert service.head() == revision and git(checkout, "status", "--porcelain") == b""
        stage = service.select(plan_id)
        for test, (old, new) in OUTPUTS.items():
            _, master = paths(test)
            assert (checkout / ("cti_" + master)).read_bytes() == old
            assert (stage / ("cti_" + master)).read_bytes() == (new if test in SELECTED else old)
        revised_source, _ = paths(SELECTED[1])
        revised = {**entries, revised_source: Entry(0o644, b"/* Different input packet source */\n")}
        try:
            service.overlay(plan_id, revised)
        except APIError as error:
            assert error.code == "precondition_changed"
        else:
            raise AssertionError("An unreviewed packet source used a promoted master")
        promoted, promoted_plans = run_plans(store, image, entries, "promoted", generation=(service, plan_id))
        reopened, _ = run_plans(store, image, entries, "reopened", originals=plans)
        assert {name: item["tag"] for name, item in promoted.items()} == {
            name: "SuccessExec" if name in SELECTED else "DiffPgmOut" for name in OUTPUTS}
        assert {item["tag"] for item in reopened.values()} == {"DiffPgmOut"}
        snapshot = Catalog(store)
        for test, (old, new) in OUTPUTS.items():
            for runs, expected in ((original, old), (reopened, old), (promoted, new if test in SELECTED else old)):
                assert snapshot.items["attempt"][runs[test]["id"]]["baseline_id"] == "native-master:" + sha256(expected)
                assert store.read_object(sha256(expected)) == expected
        assert all(snapshot.manifests[identifier] == manifest for identifier, manifest in original_evidence.items())
        assert all(path.read_bytes() == raw for path, raw in archive_snapshot.items())
        service.rollback(plan_id)
        assert service.review(plan_id)["state"] == "aborted"
        assert all((stage / ("cti_" + paths(test)[1])).read_bytes() == OUTPUTS[test][1] for test in SELECTED)
        pinned, _ = run_plans(store, image, entries, "pinned-after-withdrawal", originals=promoted_plans)
        assert {test: item["tag"] for test, item in pinned.items()} == {
            test: item["tag"] for test, item in promoted.items()}
        print(json.dumps({**result, "platform": platform, "separate_units_promoted": 2,
                          "old_and_new_plans_compared_independently": True, "unselected_baseline_unchanged": True,
                          "active_checkout_and_original_evidence_unchanged": True,
                          "different_packet_source_blocked": True,
                          "pinned_plans_survived_withdrawal": True,
                          "withdrawal_preserved_staged_files": True}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
