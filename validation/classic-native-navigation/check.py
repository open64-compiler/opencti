"""Qualify native Classic refresh and file viewing in disposable deployments."""

from hashlib import sha256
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

from cti.classic_details import case_id, export_cases
import producers
from cti.classic_refresh import refresh
from cti.classic_schedules import read_options, snapshot as schedule_view
from cti.registries import registry
from cti.serve import make_server
from cti.store import Store

DETAILS = runpy.run_path(str(ROOT / "validation/classic-details/check.py"))
REFERENCE = DETAILS["REFERENCE"]
SITE = DETAILS["SITE"]
PREFIX = DETAILS["PREFIX"]
CAPTURE = DETAILS["CAPTURE"]


def main():
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    os.environ["TZ"] = "UTC"
    time.tzset()
    with TemporaryDirectory(prefix="opencti-classic-native-") as directory:
        root = Path(directory).resolve()
        env = {**os.environ, "CTI_HOME": str(root / "site"), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
               "CT": "/usr/bin/true", "CAT": "/bin/cat", "CTI_SHELL": "/bin/sh", "REPOSITORY_TYPE": "SVN"}
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            env.setdefault("CTI_CHROME_PATH", chrome)
        assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to a Chromium executable"
        old_module = root / "readTestResultTypes.pm"
        old_module.write_bytes(subprocess.check_output(
            ["git", "show", "3f14b9a:Scripts/drivers/lib/readTestResultTypes.pm"], cwd=ROOT))
        legacy_keys = subprocess.check_output(
            ["perl", "-I" + str(root), "-I" + str(ROOT / "Scripts/drivers/lib"), "-MreadTestResultTypes",
             "-e", 'print join("\n", sort keys %{ { readTestResultTypes() } }), "\n"'],
            cwd=root, env={**env, "TM_CONF_DIR": str(ROOT / "conf")}, text=True).splitlines()
        native_keys = sorted(item["key"] for item in registry("results")["entries"])
        assert legacy_keys == native_keys
        schedule, seed, log, work, source, unit = DETAILS["fixture"](root, env, epoch)
        cases = root / "cases"
        options = cases / "reference.opt"
        options.write_text('export PART=additional.opt\n. "$CTI_GROUPS/$PART"\n')
        (cases / "additional.opt").write_text('export OPT_LEVEL=3\nsource nested.opt\n')
        (cases / "nested.opt").write_text('export NESTED=1\n. reference.opt\n. "$(whoami)"\n. ../not-approved.txt\n')
        log.write_text(log.read_text().replace(str(source / "reference.opt"), str(options)) + "# New copied run\n"
                       + "# Total Number of PASSES = 103\n" + "".join(f"Regression/passed{i}.c\n" for i in range(103)))
        os.utime(log, (epoch, epoch))
        (unit / "B.compile.err").write_text("B.c:1:2: error: fresh compiler diagnostic\n")
        (unit / "D.out.diff").write_text("< actual\n> reference\n")
        tmout = log.with_suffix(".log.tmout")
        tmout.write_text("launcher output\nAdding 19: queued\nLaunching 19: abc\nCompleted 19: done\nNew group 21: next\n")
        rerun = work / "rerun.native.log"
        build, urls = producers.check(root, log, rerun)
        rerun.with_suffix(".opt").write_text("export RERUN_ONLY=1\n")
        rerun.with_suffix(".out").write_text("TM output from rerun.native.out\n")
        (work / "rerun.escape.log").symlink_to(root / "not-approved.txt")
        # The stock comparator operates only on this disposable work tree.
        script = """
        my %cache;
        CTI_lib::update_cache_bucket(time, $ARGV[0], $ARGV[1], \\%cache, 1);
        print JSON::PP->new->encode($cache{$ARGV[0]});
        """
        expected = json.loads(REFERENCE["execute"](root / "site", env, "-MCTI_lib", "-MJSON::PP", "-e", script,
                                                    str(log), str(work)))
        # Disable the executable inputs before the Python tool and dashboard run.
        (cases / "reference.sched").unlink()
        shutil.rmtree(cases / "cache")
        snapshots = root / "refreshed.json"
        before = {path: path.read_bytes() for path in (schedule, seed, log, options, tmout, rerun)}
        result = refresh(schedule, seed, snapshots, (cases,))
        assert all(path.read_bytes() == data for path, data in before.items())
        cell = json.loads(snapshots.read_bytes())["buckets"][0]["cells"]["fri"]
        assert cell["status"] == [int(value) for value in expected.pop("STATUS")]
        assert {item["test"]: item["type"] for item in cell["failures"]} == {
            test: item["ERR_TYPE"] for test, item in expected.items()
        }
        messages = {item["test"]: item["message"] for item in cell["failures"]}
        assert messages[PREFIX + "B.c"] == expected[PREFIX + "B.c"]["ERR_MSG"]
        assert messages[PREFIX + "D.c"] == expected[PREFIX + "D.c"]["ERR_MSG"]
        assert cell["reruns"] == [str(rerun)]
        native = root / "definition.json"
        native.write_text(json.dumps({"schema": "opencti.classic-definition/v1", "rows": [
            {"options": str(options), "log": str(cases / "alpha/DAY/summary.log"), "days": ["fri"], "view": "alpha"}
        ]}))
        native_schedule = root / "native-schedule.json"
        native_failures = root / "native-failures.json"
        subprocess.run([sys.executable, "-B", "-m", "cti.classic_refresh", "--definition", str(native),
                        "--schedule", str(native_schedule), "--output", str(native_failures), "--artifact-root", str(cases)],
                       cwd=ROOT, check=True, capture_output=True)
        generated = json.loads(native_schedule.read_bytes())
        assert generated["schema"] == "opencti.classic-schedule/v2"
        assert generated["rows"][0]["logs"]["fri"] == str(log)
        view = schedule_view("native", generated, read_options("", generated["defaults"]), SITE, now=epoch)
        assert view["links"]["start"] is None
        new_cell = json.loads(native_failures.read_bytes())["buckets"][0]["cells"]["fri"]
        assert new_cell["failures"] == [{**item, "known": False} for item in cell["failures"]]

        (unit / "B.linked.file").symlink_to("B.core")
        (unit / "B.c.file").write_text("0:B.c:SrcFilechange\n")
        (unit / "core").write_text("unknown owner")
        (unit / "core.B").symlink_to(unit / "B.c")
        for case in ("B", "Other"):
            cores = unit / f".{case}.run.12abcd/cores"
            cores.mkdir(parents=True)
            (cores / "core.234").write_bytes(b"\0owned " + case.encode())
        archive = root / "details"
        export_cases(schedule, snapshots, archive, (work,), (source,), ("fri",), (PREFIX + "B.c",), include_cores=True)
        key = case_id(str(log), sha256(log.read_bytes()).hexdigest(), PREFIX + "B.c")
        case = json.loads((archive / "cases" / (key + ".json")).read_bytes())
        saved = {item["name"]: item["object"] for item in case["artifacts"] if item["role"] == "core" and item["object"]}
        assert set(saved) == {"B.core", ".B.run.12abcd/cores/core.234"}, saved
        for name, digest in saved.items():
            assert (archive / "objects" / digest).read_bytes() == (unit / name).read_bytes()
            (unit / name).unlink()
        conf = root / "reference"
        conf.mkdir()
        (conf / "TestLevelCustomizableOptions.conf").write_text("TEST_OPT@site <tag>\n")
        (conf / "TestResultTypes.conf").write_text("SomeError@MY ERROR@local@@message\nOldResult@OR@old style\n")
        (conf / "SavedOptions.conf").write_text("ZZZ\nAAA\n")
        (conf / "UnsavedOptions.conf").write_text("PRIVATE_VAR\n")
        links = root / "links.json"
        links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [
            {"id": CAPTURE, "log": str(log), "test": PREFIX + "B.c", "dashboard_url": SITE,
             "log_sha256": sha256(log.read_bytes()).hexdigest()}
        ]}))
        store = Store.create(root / "state")
        args = {"legacy_url": SITE, "classic_schedules": (f"demo={schedule}",),
                "classic_failures": (f"demo={snapshots}",), "classic_failure_links": links,
                "classic_details": (f"demo={archive}",)}
        triage = cases / "triage + review.log"
        triage.write_text("First line\n<script>literal & safe</script>\n")
        raw = triage.read_bytes()
        second = cases / "second.log"
        second.write_text("Separate registration\n")
        registered = f"demo={triage}"
        for allowed, logs in [
            ((), [registered]), ((str(cases),), [f"unknown={triage}"]),
            ((str(cases),), [f"demo={root}/private"]), ((str(cases),), [registered, registered]),
            ((str(cases),), [f"demo={cases}/../private"]),
        ]:
            try:
                with make_server(0, store.root, classic_artifact_roots=allowed, classic_triage_logs=logs, **args):
                    raise AssertionError("invalid triage registration accepted")
            except ValueError as error:
                assert "triage" in str(error) or "absolute paths" in str(error), error
        staged = cases / "dtm.log"
        staged.write_text("staged scheduler output\n")
        server = make_server(0, store.root, classic_artifact_roots=(str(cases),), classic_files=[f"demo={staged}"],
                             classic_triage_logs=[registered, f"demo={second}"], classic_builds=[build],
                             classic_link_origin=SITE, classic_registry_dir=conf, classic_option_vars=[f"CTI_GROUPS={cases}"],
                             **{**args, "legacy_url": None})
        # Site definitions are a startup snapshot. Web requests cannot replace those files.
        (conf / "SavedOptions.conf").unlink()
        (conf / "SavedOptions.conf").symlink_to(root / "not-approved.txt")
        try:
            registry("options", conf=conf)
            raise AssertionError("symlinked site registry was accepted")
        except ValueError:
            pass
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with patch("cti.classic_failures.time", return_value=epoch), patch("cti.classic_schedules.time", return_value=epoch):
                output = subprocess.run(["node", str(HERE / "browser.cjs"),
                                         f"http://127.0.0.1:{server.server_address[1]}", str(log),
                                         str(options), CAPTURE, str(triage), str(second), *urls, str(links)],
                                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=150)
            assert output.returncode == 0, output.stdout + output.stderr
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        assert triage.read_bytes() == raw
        with make_server(0, store.root, **args) as legacy:
            assert "/classic-file" not in legacy.routes
            with patch("cti.classic_failures.time", return_value=epoch):
                data = legacy.resolver("/v1/classic-failures/demo", "old_log=1", None).read()
            assert data["rows"][0]["cells"][0]["log"].startswith(SITE + "/cgi-bin/get-log-file.cgi")
        print(json.dumps({**json.loads(output.stdout), **result, "classic_status_and_type_parity": True,
                          "classic_compile_and_diff_diagnostics_matched": True, "native_definition_without_perl": True,
                          "original_evidence_unchanged_by_refresh": True, "classic_fallback_preserved": True, "retired_module_result_keys_matched": len(native_keys)}, indent=2))


if __name__ == "__main__":
    main()
