"""Check automatic replay with real immutable packets and a mock Docker engine."""

from contextlib import contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch
from zipfile import ZipFile

from cti.api import APIError
from cti.catalog import Catalog
from cti.ingest import Batch
from cti.records import canonical, identity
from cti.snapshots import Entry, pack
from cti.store import Store, sha256
from cti.triage_replay import OUTPUT_LIMIT, _capture, _READ_DIAGNOSTIC, fresh_replay, replay_problem
from tools.cti_session.capture import normalize, SessionError
from tools.cti_session.cli import Sessions


class ReplayTest(unittest.TestCase):
    key = ["triage", "run", "Perf/ex1", "original"]
    aid = identity("attempt", key)
    marker = b"1c1\n< 98\n---\n> 97\n"
    diagnostic = b"ex1.cc:1: error: sample compiler rejection\n"

    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.store = Store.create(self.root / "state")
        sessions = patch("cti.replay.Sessions", autospec=True)
        self.engine = sessions.start().return_value
        self.addCleanup(sessions.stop)
        self.engine.prepare.side_effect = [
            {"session_id": name, "cwd": "/tmp/opencti/output/work/Perf/ex1"} for name in ("first", "second")]

        @contextmanager
        def phase_command(session, name, *, script):
            yield ["docker", "exec", session, "phase", name, script], 40, session

        self.engine.phase_command.side_effect = phase_command

    def capture(self, *, compiler=False, missing=None, stages=None, signal=None):
        batch = Batch()
        prefix = "groups/Perf/ex1/Src/"
        inputs = {prefix + "ex1.cc": Entry(0o644, b"pristine source"),
                  prefix + "prepare": Entry(0o755, b"input hook"),
                  prefix + "alias": Entry(0o777, None, "prepare"),
                  prefix + "empty": Entry(0o755, None)}
        files = [[name, name.removeprefix(prefix)] for name in inputs]
        stages = stages or [("compile", "checked", 1 if compiler else 0),
                            ("run", "unchecked" if compiler else "marker", None if compiler else 0)]
        recipe = {"unit": "Perf/ex1", "stem": "ex1", "files": files, "application": not compiler, "phases": []}
        observed = []
        retained = {"ex1.compile.sh": b"cc -c ex1.cc", "ex1.run.sh": b"make validate", "ex1.env": b"export TEST=1",
                    "ex1.cc": b"mutated source", "prepare": b"modified", "ex1": b"stale executable",
                    "ex1.o": b"stale object", "ex1.err": self.diagnostic if compiler else b"",
                    "run/previous": b"stale output", "generated.run.sh": b"generated", "compare.results": self.marker}
        for name, mode, code in stages:
            step = {"name": name, "mode": mode, "argv": [[name]]}
            if name == "compare":
                step["suffix"] = "compare-out"
            recipe["phases"].append(step)
            retained.setdefault("ex1." + step.get("suffix", name) + ".sh", b"true")
            if code is not None:
                observed.append({"phase": name, "disposition": "continue",
                                 "steps": [{"argv": [name], "returncode": code, "signal": signal}]})
        observed[-1]["disposition"] = "failed"
        if missing:
            retained.pop(missing)
        raw = pack({"work/Perf/ex1/" + name: Entry(0o644, data) for name, data in retained.items()})
        plan = batch.data(b"plan")
        roles = {"inputs.tar": batch.data(pack(inputs)), "results.tar": batch.data(raw), "plan.json": plan}
        native = {"unit": "Perf/ex1", "stem": "ex1", "files": files, "test": self.key[2], "platform": "linux/arm64",
                  "inputs_sha256": roles["inputs.tar"], "image_id": "sha256:" + "a" * 64}
        batch.add("campaign", self.key[:1], {})
        batch.add("test", [self.key[0], self.key[2]], {})
        batch.add("run", self.key[:2], {"native_plan_id": plan})
        batch.add("attempt", self.key, {"status": "failed", "raw_tag": "CompileErr" if compiler else "DiffPgmOut",
                                        "native_replay": native})
        batch.add("pin", ["native-retention:" + self.aid], {"sha256": plan, "roles": roles}, roles.values())
        report = {"phases": observed, "verdict": "failed", "tag": "CompileErr" if compiler else "DiffPgmOut",
                  "recipe_sha256": sha256(canonical(recipe)), "archive_sha256": roles["results.tar"]}
        batch.artifact(self.key, {"recipe.json": canonical(recipe), "observation.json": canonical(report), **retained})
        batch.add("collection", self.key, {"state": "acknowledged", "manifest_version": 1})
        self.store.commit("capture", batch.records, batch.objects)
        return Catalog(self.store, session_state=self.root / "sessions")

    def test_triage_preview_never_prepares_a_bundle_and_replay_requires_opt_in(self):
        catalog = self.capture()
        route = "/v1/attempts/" + self.aid + "/triage"
        with patch.object(catalog.replay, "bundle", side_effect=AssertionError("must not build a bundle")):
            enabled = catalog.resolve(route, "", {}, enable_replay=True).read()
            self.assertTrue(enabled["replay_available"])
            self.assertTrue(enabled["terminal_available"])
            disabled = catalog.resolve(route, "", {}, enable_replay=False).read()
            self.assertFalse(disabled["replay_available"])
            self.assertIn("--enable-replay", disabled["replay_problem"])
            with self.assertRaises(APIError) as rejected:
                catalog.resolve(route + "-replay", "", {}, enable_replay=False).write({})
            self.assertEqual((rejected.exception.status, rejected.exception.code), (403, "replay_disabled"))
        self.engine.prepare.assert_not_called()

    def test_two_private_replays_start_clean_and_keep_terminal_evidence(self):
        catalog = self.capture()
        source = catalog.portable[self.aid]
        _, terminal = catalog.replay.bundle(self.aid, source)
        with ZipFile(BytesIO(terminal)) as original:
            self.assertIn(b"stale output", original.read("work.tar"))
        self.assertIsNone(replay_problem(catalog, self.aid))
        self.engine.prepare.assert_not_called()
        before = {p: p.read_bytes() for p in self.store.root.rglob("*") if p.is_file()}
        for index, marker in enumerate([self.marker, b"new difference"]):
            with patch("cti.triage_replay._capture", side_effect=[
                    (0, b"", False), (1, b"validation", False), (0, marker, False)]) as run:
                result = fresh_replay(catalog, self.aid)
            self.assertEqual(result["outcome"], "failed")
            self.assertEqual(result["failure_phase"], "run")
            self.assertEqual(result["diagnostic_match"], index == 0)
            self.assertIn(marker.decode(), result["phases"][1]["output"])
            self.assertEqual(run.call_args.args[0][-2], "compare.results")
            with ZipFile(BytesIO(self.engine.prepare.call_args.args[0].bundle)) as bundle:
                spec = normalize(json.loads(bundle.read("session.json")))
                self.assertEqual(list(spec["phases"]), ["compile", "run"])
                with tarfile.open(fileobj=BytesIO(bundle.read("work.tar"))) as work:
                    self.assertEqual(work.extractfile("work/Perf/ex1/ex1.cc").read(), b"pristine source")
                    self.assertEqual(work.extractfile("work/Perf/ex1/ex1.env").read(), b"export TEST=1")
                    self.assertEqual(work.getmember("work/Perf/ex1/prepare").mode, 0o755)
                    self.assertEqual(work.getmember("work/Perf/ex1/alias").linkname, "prepare")
                    self.assertTrue(work.getmember("work/Perf/ex1/empty").isdir())
                    for stale in ("run/previous", "compare.results", "generated.run.sh", "ex1", "ex1.o", "ex1.err"):
                        self.assertNotIn("work/Perf/ex1/" + stale, work.getnames())
        self.assertEqual(self.engine.remove.call_args_list, [call("first", quiet=True), call("second", quiet=True)])
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.root.rglob("*") if p.is_file()})

    def test_first_failed_phase_stops_and_returns_compiler_diagnostic(self):
        catalog = self.capture(compiler=True)
        with patch("cti.triage_replay._capture", return_value=(1, self.diagnostic, False)):
            result = fresh_replay(catalog, self.aid)
        self.assertEqual(result["phases"], [{"name": "compile", "exit_code": 1,
                                             "output": self.diagnostic.decode(), "truncated": False}])
        self.assertTrue(result["diagnostic_match"] and result["cleaned_up"])
        self.engine.phase_command.assert_called_once_with("first", "compile", script="ex1.compile.sh")
        self.engine.remove.assert_called_once_with("first", quiet=True)

    def test_original_compile_failure_never_runs_later_unchecked_script(self):
        catalog = self.capture(compiler=True, missing="ex1.run.sh")
        self.assertIsNone(replay_problem(catalog, self.aid))
        with patch("cti.triage_replay._capture", return_value=(0, b"", False)):
            result = fresh_replay(catalog, self.aid)
        self.assertEqual(result["outcome"], "passed")
        self.assertEqual([p["name"] for p in result["phases"]], ["compile"])
        self.engine.phase_command.assert_called_once_with("first", "compile", script="ex1.compile.sh")

    def test_setup_compile_and_link_are_distinct_in_receipt_and_execution(self):
        catalog = self.capture(stages=[("setup", "checked", 0), ("compile", "checked", 0), ("link", "checked", 1)])
        with patch("cti.triage_replay._capture", side_effect=[(0, b"", False), (0, b"", False), (1, b"link", False)]):
            result = fresh_replay(catalog, self.aid)
        names = ["setup", "compile", "link"]
        self.assertEqual([p["name"] for p in result["phases"]], names)
        self.assertEqual(result["failure_phase"], "link")
        self.assertEqual(self.engine.phase_command.call_args_list,
                         [call("first", "compile", script="ex1." + name + ".sh") for name in names])

    def test_earlier_failure_never_claims_a_diagnostic_match(self):
        catalog = self.capture()
        with patch("cti.triage_replay._capture", return_value=(1, self.diagnostic, False)):
            result = fresh_replay(catalog, self.aid)
        self.assertEqual(result["failure_phase"], "compile")
        self.assertIsNone(result["diagnostic_match"])

    def test_negative_and_diagnostic_expectations_require_manual_replay(self):
        for mode in ("negative", "diagnostic"):
            with self.subTest(mode=mode):
                self.store = Store.create(self.root / mode)
                catalog = self.capture(stages=[("compile", mode, 0)])
                self.assertIn(mode, replay_problem(catalog, self.aid))
                with self.assertRaisesRegex(APIError, "Terminal"):
                    fresh_replay(catalog, self.aid)
        self.engine.prepare.assert_not_called()

    def test_signal_failure_requires_manual_replay(self):
        catalog = self.capture(stages=[("run", "unchecked", -6)], signal=6)
        self.assertIn("signal", replay_problem(catalog, self.aid))
        with self.assertRaisesRegex(APIError, "Terminal"):
            fresh_replay(catalog, self.aid)
        self.engine.prepare.assert_not_called()

    def test_unchecked_prior_nonzero_exit_cannot_be_treated_as_a_failure(self):
        catalog = self.capture(stages=[("run", "unchecked", 7), ("compare", "exit_compare", 1)])
        self.assertIn("did not check", replay_problem(catalog, self.aid))
        with self.assertRaisesRegex(APIError, "Terminal"):
            fresh_replay(catalog, self.aid)
        self.engine.prepare.assert_not_called()

    def test_zero_unchecked_run_allows_comparison_but_a_changed_exit_is_inconclusive(self):
        catalog = self.capture(stages=[("run", "unchecked", 0), ("compare", "exit_compare", 1)])
        with patch("cti.triage_replay._capture", side_effect=[(0, b"", False), (1, b"diff", False)]):
            result = fresh_replay(catalog, self.aid)
        self.assertEqual(result["failure_phase"], "compare")
        self.assertEqual(result["outcome"], "failed")
        with patch("cti.triage_replay._capture", return_value=(7, b"", False)):
            result = fresh_replay(catalog, self.aid)
        self.assertEqual(result["outcome"], "error")
        self.assertIsNone(result["diagnostic_match"])
        self.assertIn("Terminal", result["phases"][0]["output"])
        self.assertEqual(len(result["phases"]), 1)

    def test_timeout_and_worker_errors_cannot_match_retained_diagnostics(self):
        catalog = self.capture()
        for code, outcome in [(124, "timeout"), (125, "error")]:
            with patch("cti.triage_replay._capture", side_effect=[(0, b"", False), (code, b"", False)]) as run:
                result = fresh_replay(catalog, self.aid)
            self.assertEqual(result["outcome"], outcome)
            self.assertIsNone(result["diagnostic_match"])
            self.assertEqual(run.call_count, 2)
        self.assertEqual(self.engine.remove.call_count, 2)

    def test_no_fallback_to_original_marker_and_no_false_positive_on_success(self):
        catalog = self.capture()
        with patch("cti.triage_replay._capture", side_effect=[
                (0, b"", False), (2, b"make failed", False), (1, b"missing marker", False)]):
            failure = fresh_replay(catalog, self.aid)
        self.assertIsNone(failure["diagnostic_match"])
        self.assertEqual(failure["phases"][1]["output"], "make failed")
        with patch("cti.triage_replay._capture", return_value=(0, b"", False)):
            success = fresh_replay(catalog, self.aid)
        self.assertEqual(success["outcome"], "passed")
        self.assertIsNone(success["failure_phase"])
        self.assertIsNone(success["diagnostic_match"])

    def test_changed_saved_file_blocked_before_session_creation(self):
        catalog = self.capture()
        manifest = catalog.manifests[self.aid]["entries"]
        next(item for item in manifest if item["path"] == "ex1.compile.sh")["sha256"] = "0" * 64
        with self.assertRaisesRegex(APIError, "ex1.compile.sh"):
            fresh_replay(catalog, self.aid)
        self.engine.prepare.assert_not_called()

    def test_missing_recipes_and_unavailable_evidence_block_before_preparation(self):
        catalog = self.capture(missing="ex1.run.sh")
        self.assertIn("ex1.run.sh", replay_problem(catalog, self.aid))
        with self.assertRaises(APIError):
            fresh_replay(catalog, self.aid)
        catalog.unavailable_objects.add("unavailable")
        self.assertIn("Restore", replay_problem(catalog, self.aid))
        self.engine.prepare.assert_not_called()

    def test_transport_failure_cleans_up_and_reports_any_cleanup_error(self):
        catalog = self.capture()
        with patch("cti.triage_replay._capture", side_effect=OSError("disconnected")):
            with self.assertRaisesRegex(APIError, "disconnected"):
                fresh_replay(catalog, self.aid)
            self.engine.remove.assert_called_once_with("first", quiet=True)
            self.engine.remove.side_effect = SessionError("offline")
            with self.assertRaisesRegex(APIError, "private replay session second"):
                fresh_replay(catalog, self.aid)

    def test_output_limit_and_host_deadline(self):
        noisy = [sys.executable, "-c", "import os; os.write(2, b'x' * 2000000 + b'end')"]
        status, output, cut = _capture(noisy, 10)
        self.assertEqual((status, len(output), output[-3:], cut), (0, OUTPUT_LIMIT, b"end", True))
        self.assertEqual(_capture([sys.executable, "-c", "import time; time.sleep(20)"], 0.2)[0], 124)

    def test_diagnostic_reader_refuses_symlinks_hardlinks_and_pipes(self):
        path = self.root / "compare.results"
        path.write_bytes(self.marker)
        command = [sys.executable, "-I", "-c", _READ_DIAGNOSTIC, str(path), str(OUTPUT_LIMIT)]
        self.assertEqual(_capture(command, 5), (0, self.marker, False))
        other = self.root / "other"
        path.rename(other)
        path.symlink_to(other)
        self.assertNotEqual(_capture(command, 5)[0], 0)
        path.unlink()
        os.link(other, path)
        self.assertNotEqual(_capture(command, 5)[0], 0)
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(_capture(command, 5)[0], 1)

    def test_terminal_and_automatic_replay_share_phase_checks_and_timeout(self):
        sessions = Sessions(self.root)
        sid = "a" * 32
        private = self.root / sid
        private.mkdir()
        (private / "session.json").write_bytes(canonical({"session_id": sid, "phases": {"compile": ["x.compile.sh"]},
                                                          "resources": {"timeout_seconds": 12}}))
        readiness = private / "readiness.json"
        readiness.write_bytes(canonical({"replay_ready": True}))
        with patch.object(sessions, "running", return_value="container"), patch("subprocess.run") as run:
            run.return_value.returncode = 17
            self.assertEqual(sessions.phase(sid, "compile"), 17)
            with sessions.phase_command(sid, "compile") as (argv, timeout, container):
                self.assertEqual((container, timeout), ("container", 22))
                self.assertIn("12s", argv)
                self.assertEqual(argv[-3:], ["entry", "phase", "compile"])
                run.assert_called_once_with(argv, timeout=timeout)
            with self.assertRaises(SessionError):
                sessions.phase(sid, "run")
            with sessions.phase_command(sid, "compile", script="x.compile.sh") as (argv, _, _):
                self.assertEqual(argv[-5:], ["entry", "exec", "/bin/bash", "--", "./x.compile.sh"])
            with self.assertRaises(SessionError):
                with sessions.phase_command(sid, "compile", script="x.run.sh"):
                    self.fail("Unexpected recipe accepted")
            readiness.write_bytes(canonical({"replay_ready": False}))
            with self.assertRaises(SessionError):
                sessions.phase(sid, "compile")
            self.assertEqual(run.call_count, 1)
