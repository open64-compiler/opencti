"""Compare real Classic and native diagnostic runs and stage a mixed baseline review."""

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
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store, atomic_write, canonical, sha256

SINGLE = runpy.run_path(str(ROOT / "validation/classic-baseline-promotion/check.py"))
UNIT = "Regression/DiagnosticPromotion"
STEM, RUNTIME = "negative", "runtime"
DIAG, RUN = f"{UNIT}/{STEM}.c", f"{UNIT}/{RUNTIME}.c"
DIAG_MASTER = f"groups/{UNIT}/Masters/{STEM}.err"
RUN_MASTER = f"groups/{UNIT}/Masters/{RUNTIME}.out"
OLD = {DIAG: b"original diagnostic master\n", RUN: b"original runtime baseline\n"}
ACTUAL = {DIAG: b"negative.c:2:2: error: #error fixture compiler diagnostic\n",
          RUN: b"observed runtime\n"}
COMPILE_FLAGS = "-fno-diagnostics-show-caret -fdiagnostics-color=never"


def packet_entries():
    manifest = {"schema": "opencti.regression-suite/v1", "unit": UNIT,
                "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
                "cases": {f"{STEM}.c": {"diagnostic": {"baseline": f"{STEM}.err", "exit_code": 1}},
                          f"{RUNTIME}.c": {"allow_overrides": True}}}
    options = (f'export SELECTIONS={UNIT}\nexport TESTS="{STEM}.c {RUNTIME}.c"\n'
               f'export CC_OPTIONS="{COMPILE_FLAGS}"\nexport CC=/usr/bin/gcc\n'
               'export DATA_MODE=\nexport DATA_MODE_CHECK=false\n'
               'export MASTER_FILE_PATH="../Masters"\nexport RUN_TESTS_CHECK_EXIT=true\n'
               'export RUN_TESTS_PAD_OUTPUT=false\n')
    return {
        "regression-suite.json": Entry(0o644, canonical(manifest)),
        "run.opt": Entry(0o644, options.encode()),
        "groups/Regression/tmconfig": Entry(0o644, b"CHILDREN=DiagnosticPromotion\nUNIT_DRIVER=regression.pl\n"),
        f"groups/{UNIT}/Src/{STEM}.c": Entry(0o644, b"#ifndef IGNORE_DIAGNOSTIC\n"
                                                           b"#error fixture compiler diagnostic\n"
                                                           b"#endif\nint main(void) { return 0; }\n"),
        f"groups/{UNIT}/Src/{RUNTIME}.c": Entry(0o644, b'#include <stdio.h>\n'
                                                              b'int main(void) { puts("observed runtime"); return 0; }\n'),
        DIAG_MASTER: Entry(0o644, OLD[DIAG]),
        RUN_MASTER: Entry(0o644, OLD[RUN]),
    }


def run_classic(root, entries):
    fixture, results = root / "classic-inputs", root / "classic-results"
    fixture.mkdir()
    results.mkdir()
    for name, entry in entries.items():
        if name.startswith("groups/"):
            path = fixture / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(entry.data)
    (fixture / f"groups/{UNIT}/Src/{STEM}.tmconfig").write_text(
        "CT_NEG=true\nCT_DIFF=true\nCT_CHECK_EXIT=true\nLINK_TESTS=false\nRUN_TESTS=false\n")
    base_options = (ROOT / "validation/phase0/legacy/fixtures/phase0.opt").read_text().splitlines()
    options = [line for line in base_options if not line.startswith("export SELECTIONS=")]
    options.extend([f"export SELECTIONS={UNIT}", f'export TESTS="{STEM}.c {RUNTIME}.c"',
                    'export MASTER_FILE_PATH="../Masters"', "export CT_DIFF_TESTING=true",
                    f'export CC_OPTIONS="{COMPILE_FLAGS}"', "export RUN_TESTS_PAD_OUTPUT=false",
                    "export RUN_TESTS_CHECK_EXIT=true"])
    (fixture / "run.opt").write_text("\n".join(options) + "\n")
    result = subprocess.run(
        ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--platform", "linux/arm64",
         "--tmpfs", "/tmp:rw,exec,nosuid", "--cap-drop", "ALL", "--workdir", "/results",
         "--mount", f"type=bind,source={fixture},target=/fixtures,readonly",
         "--mount", f"type=bind,source={results},target=/results",
         os.environ.get("CTI_CLASSIC_DIAGNOSTIC_IMAGE", "opencti:phase0-legacy-ft01-ft03"),
         "/bin/bash", "-ec", "mkdir -p /tmp/dTM; /usr/bin/perl /opt/cti/bin/TM.pl -nod -nomail "
         "-f /fixtures/run.opt -w /results/work -l /results/summary.log run"],
        capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    work = results / "work" / UNIT
    for stem, suffix, tag, expected in ((STEM, "err", "DiffCcLdMsg", ACTUAL[DIAG]),
                                        (RUNTIME, "out", "DiffPgmOut", ACTUAL[RUN])):
        assert (work / f"{stem}.result").read_text().strip() == tag, result.stdout + result.stderr
        assert (work / f"{stem}.{suffix}").read_bytes() == expected
    return fixture, results


def archive_classic(root, fixture, results):
    classic, archive = root / "archive-inputs", root / "archive"
    classic.mkdir()
    options = classic / "run.opt"
    shutil.copyfile(fixture / "run.opt", options)
    original_work = results / "work" / UNIT
    original_log = (results / "summary.log").read_bytes()
    variants = ("matching", "wrong-stderr", "missing-stderr", "wrong-compiler-exit", "unexpected-success",
                "missing-compare-script", "custom-compare-script", "missing-meta-script", "wrong-compile-guard",
                "wrong-classic-result")
    rows, cases = [], {}
    for key in variants:
        base = classic / key
        originals = base / "sources"
        originals.mkdir(parents=True)
        work = base / "work"
        unit = work / UNIT
        unit.mkdir(parents=True)
        shutil.copyfile(results / "work/TMEnv", work / "TMEnv")
        for stem, kind in ((STEM, "err"), (RUNTIME, "out")):
            source = f"{stem}.c"
            master = f"{stem}.{kind}"
            shutil.copyfile(fixture / f"groups/{UNIT}/Src/{source}", originals / source)
            shutil.copyfile(fixture / f"groups/{UNIT}/Masters/{master}", originals / master)
            (unit / source).symlink_to(originals / source)
            (unit / (master + ".master")).symlink_to(originals / master)
            for filename in (f"{stem}.compile.sh", f"{stem}.compare-{kind}.sh", f"{stem}.sh", f"{stem}.result",
                             f"{stem}.env", f"{stem}.{kind}", f"{stem}.{kind}.diff"):
                if stem == STEM and ((key == "missing-stderr" and filename == master)
                                     or (key == "missing-compare-script" and filename.endswith(".compare-err.sh"))
                                     or (key == "missing-meta-script" and filename == f"{stem}.sh")):
                    continue
                content = (original_work / filename).read_bytes()
                if stem == STEM and key == "wrong-stderr" and filename == master:
                    content = b"stdout is not a compiler diagnostic\n"
                if stem == STEM and key == "custom-compare-script" and filename.endswith(".compare-err.sh"):
                    assert b"errDiff.pl" in content
                    content = content.replace(b"errDiff.pl", b"fixture-custom.pl")
                if stem == STEM and key == "wrong-compile-guard" and filename.endswith(".compile.sh"):
                    assert b'RET = 0' in content
                    content = content.replace(b'RET = 0', b'RET != 0')
                if stem == STEM and key == "wrong-classic-result" and filename == f"{stem}.result":
                    content = b"CompileErr\n"
                (unit / filename).write_bytes(content)
        log = base / "fri" / "summary.log"
        log.parent.mkdir()
        normalized = original_log.replace(b"/results/work", os.fsencode(work)).replace(
            b"/fixtures/run.opt", os.fsencode(options))
        log.write_bytes(normalized)
        digest = sha256(normalized)
        cases[key] = case_id(str(log), digest, DIAG)
        if key == "matching":
            cases["runtime"] = case_id(str(log), digest, RUN)
        rows.append({"options": str(options), "view": key, "days": ["fri"],
                     "log": str(base / "DAY/summary.log")})
    definition = root / "definition.json"
    definition.write_bytes(canonical({"schema": "opencti.classic-definition/v1", "rows": rows}))
    schedule, snapshot = initialize(definition, root, ROOT / "conf/TestResultTypes.conf")
    assert refresh_snapshot(snapshot, (classic,)) == {"logs_with_evidence": len(variants), "failure_rows": len(variants) * 2}
    schedule_path, failure_path = root / "schedule.json", root / "failures.json"
    schedule_path.write_bytes(canonical(schedule))
    failure_path.write_bytes(canonical(snapshot))
    assert export_cases(schedule_path, failure_path, archive, (classic,), (), ("fri",))["captured"] == len(variants) * 2
    shutil.rmtree(classic)
    shutil.rmtree(fixture)
    shutil.rmtree(results)
    return schedule_path, failure_path, archive, cases


def resolve(store, image, entries, *, late=(), generation=None):
    return resolve_plan(store, pack(entries), image, late=late, native_only=True, generation=generation,
                        resource_policy=ResourcePolicy({}))


def run_plan(store, plan, key, *, rerun_of=None):
    prepared = prepare(store, plan["id"], key, rerun_of=rerun_of)
    return {item["test"]: item for item in execute(store, prepared["run_key"])["attempts"]}


def with_diagnostic(entries, **changes):
    manifest = json.loads(entries["regression-suite.json"].data)
    manifest["cases"][f"{STEM}.c"]["diagnostic"].update(changes)
    return {**entries, "regression-suite.json": Entry(0o644, canonical(manifest))}


def browser(server, env, cases, state):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        result = subprocess.run(["node", str(HERE / "browser.cjs"), origin, str(state), json.dumps(cases),
                                 sha256(OLD[DIAG]), sha256(ACTUAL[DIAG])], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=90)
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
    with TemporaryDirectory(prefix="opencti-diagnostic-promotion-") as tmp:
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
        plan = resolve(store, image, entries)
        original = run_plan(store, plan, "original")
        assert original[DIAG]["tag"] == "DiagnosticMismatch" and original[RUN]["tag"] == "DiffPgmOut"
        wrong_exit = run_plan(store, resolve(store, image, with_diagnostic(entries, exit_code=2),
                                            late=(f"TESTS={STEM}.c",)), "wrong-exit")[DIAG]
        success = run_plan(store, resolve(store, image, entries, late=(
            f"TESTS={STEM}.c", f"CC_OPTIONS={COMPILE_FLAGS} -DIGNORE_DIAGNOSTIC")), "compile-success")[DIAG]
        assert wrong_exit["tag"] == "DiagnosticMismatch" and success["tag"] == "CompileBadPass"
        old_catalog = Catalog(store)
        manifests = {item["id"]: old_catalog.manifests[item["id"]] for item in original.values()}
        diag_artifacts = {row["path"]: row["sha256"] for row in manifests[original[DIAG]["id"]]["entries"]}
        assert store.read_object(diag_artifacts[f"{STEM}.err"]) == ACTUAL[DIAG]
        matching_attempts = {"runtime": original[RUN]["id"], "wrong-compiler-exit": wrong_exit["id"],
                             "unexpected-success": success["id"]}
        bindings = tuple(f"demo={identifier}={matching_attempts.get(name, original[DIAG]['id'])}"
                         for name, identifier in cases.items())
        registers = {"enable_launcher": True, "adoption_config": config, "enable_classic_promotion": True,
                     "classic_schedules": (f"demo={schedule}",), "classic_failures": (f"demo={failures}",),
                     "classic_details": (f"demo={archive}",), "classic_rerun": bindings}
        before = (store.root / "head.json").read_bytes()
        with make_server(0, store.root, **registers) as server:
            reply = browser(server, env, cases, state)
        assert (store.root / "head.json").read_bytes() == before
        generation = reply.pop("plan")
        staged = service.select(generation)
        assert service.head() == revision and not git(checkout, "status", "--porcelain")
        for test, master in ((DIAG, DIAG_MASTER), (RUN, RUN_MASTER)):
            assert (staged / ("cti_" + master)).read_bytes() == ACTUAL[test]
            assert (checkout / ("cti_" + master)).read_bytes() == OLD[test]
        alternate_master = f"groups/{UNIT}/Masters/alternate.err"
        for revised in (with_diagnostic(entries, exit_code=2), {
            **with_diagnostic(entries, baseline="alternate.err"),
            alternate_master: Entry(0o644, OLD[DIAG]),
        }):
            try:
                resolve(store, image, revised, generation=(service, generation))
            except APIError as error:
                assert error.code == "precondition_changed"
            else:
                raise AssertionError("A changed diagnostic contract used the promoted baseline")
        new_plan = resolve(store, image, entries, generation=(service, generation))
        promoted = run_plan(store, new_plan, "promoted")
        reopened = run_plan(store, plan, "reopened", rerun_of="original")
        assert {test: row["tag"] for test, row in promoted.items()} == {DIAG: "SuccessExec", RUN: "SuccessExec"}
        assert {test: row["tag"] for test, row in reopened.items()} == {DIAG: "DiagnosticMismatch", RUN: "DiffPgmOut"}
        final = Catalog(store)
        assert {row["outcome"] for row in final.ordered["phase"] if row["attempt_id"] == promoted[DIAG]["id"]} == {
            "expected_rejection"}
        for test in (DIAG, RUN):
            for attempts, expected in ((original, OLD[test]), (reopened, OLD[test]), (promoted, ACTUAL[test])):
                assert final.items["attempt"][attempts[test]["id"]]["baseline_id"] == "native-master:" + sha256(expected)
                assert store.read_object(sha256(expected)) == expected
        assert all(final.manifests[identifier] == manifest for identifier, manifest in manifests.items())
        assert all(path.read_bytes() == raw for path, raw in archive_snapshot.items())
        print(json.dumps({**reply, "platform": platform, "real_classic_and_native_diagnostics_matched": True,
                          "different_future_exit_and_master_rejected": True,
                          "promoted_diagnostic_passed_as_expected_rejection": True,
                          "original_plan_reproduced_both_failures": True,
                          "checkout_and_original_evidence_unchanged": True}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
