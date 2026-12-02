"""Check native reference, annotation and scheduling behavior on retained fixtures."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cti.adapters.regression_catalog import ResolutionError
from cti.backends.docker import DockerWorker
from cti.catalog import identity
from cti.ingest import import_phase0
from cti.native_catalog import NATIVE_OPTIONS, PLAN, pin_plan, prepare, resolve_plan
from cti.schedule import preview
from cti.serve import make_server
from cti.snapshots import Entry, pack
from cti.store import Store, sha256
from validation.phase1.test_local_service import HTTPHarness
from validation.phase3.check_p3_02 import fixture


class LocalParityTests(HTTPHarness, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.create(self.root / "state")

    def read(self, server, path):
        with closing(HTTPConnection(*server.server_address, timeout=4)) as conn:
            conn.request("GET", path)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return response.read().decode()

    def test_reference_reports_malformed_source_row_verbatim(self):
        server = self.start_server(make_server(0, self.store.root))
        status, _, body = self.call(server, "GET", "/v1/registries/options")
        entries = body["data"]
        self.assertEqual(status, 200)
        self.assertIn("CC_OPTIONS", {item["key"] for item in entries["entries"]})
        self.assertEqual(len(entries["issues"]), 1)
        self.assertIn("TestLevelCustomizableOptions.conf:APP_LANG@", entries["issues"][0]["text"])
        status, _, body = self.call(server, "GET", "/v1/registries/results")
        result = next(item for item in body["data"]["entries"] if item["key"] == "CompileErr")
        self.assertEqual((status, result["label"], result["properties"]), (200, "COMPILATION FAILURES", "CT_TRIAGEABLE"))
        self.assertIn("Test Manager reference", self.read(server, "/registries"))

    def test_annotation_history_and_report_preserve_raw_attempts(self):
        import_phase0(self.store)
        initial = self.store.records()
        other = self.store.export(self.root / "other")
        server = self.start_server(make_server(0, self.store.root, enable_annotations=True,
                                               overview_sources=[f"Archive={other.root}"]))
        select = ["alpha", "current"]
        run_id = identity("run", select)
        failed = identity("attempt", select + ["Regression/Reference/D.c", "original"])
        passed = identity("attempt", select + ["Regression/Reference/A.c", "original"])
        route = f"/v1/attempts/{failed}/annotation"
        note = {"version": 0, "action": "mark", "author": "Test maintainer", "comment": "Known fixture mismatch"}
        policy = server.intent_policy
        browser = {"Authorization": "Bearer " + policy.browser_token, "Origin": policy.origin,
                   "X-CTI-Intent": policy.browser_intent, "Content-Type": "application/json"}

        def post(value, headers=browser, path=route):
            return self.call(server, "POST", path, headers=headers, body=json.dumps(value))[::2]

        self.assertEqual(post(note, {"Content-Type": "application/json"})[0], 401)
        self.assertEqual(post(note, {**browser, "Origin": "http://foreign.example"})[0], 403)
        self.assertEqual(post(note, path="/sources/1" + route)[0], 405)
        self.assertEqual(post(note, path=f"/v1/attempts/{passed}/annotation")[0], 409)
        self.assertEqual(self.store.records(), initial)
        status, first = post(note)
        self.assertEqual((status, first["data"]["version"]), (200, 1))
        self.assertEqual(post(note), (status, first))
        self.assertEqual(post({**note, "comment": "Stale different note"})[0], 409)
        _, _, results = self.call(server, "GET", f"/v1/attempts?run={run_id}&include=known")
        marked = next(item for item in results["data"]["items"] if item["id"] == failed)
        self.assertEqual((marked["status"], marked["category"], marked["raw_tag"]), ("failed", "new", "DiffPgmOut"))
        report = self.read(server, f"/v1/runs/{run_id}/known-failures")
        self.assertIn('"Regression/Reference/D.c"\t"Known fixture mismatch"', report)
        self.assertIn('"CompileErr" (1)', report)
        self.assertEqual(post({**note, "version": 1, "action": "withdraw", "comment": "Reproduced and tracked separately"})[0], 200)
        _, _, history = self.call(server, "GET", route)
        self.assertEqual([item["known"] for item in history["data"]["recent_edits"]], [False, True])
        self.assertNotIn("Regression/Reference/D.c", self.read(server, f"/v1/runs/{run_id}/known-failures"))
        committed = self.store.records()
        self.assertEqual([record for record in committed if record["kind"] != "annotation"], initial)
        self.assertEqual(other.records(), initial)
        restored = self.store.export(self.root / "restored")
        restored.recover()
        self.assertEqual(restored.records(), committed)

    def test_preview_does_not_launch_and_one_calendar_slot_binds_to_one_plan(self):
        def pinned(packet):
            return pin_plan(self.store, packet, {"schema": PLAN, "options_reader": NATIVE_OPTIONS,
                                                "inputs_sha256": sha256(packet), "tests": []})["id"]

        plan = pinned(b"first")
        rules = [{"name": "morning", "plan": plan, "weekdays": ["mon"], "at": "08:00"}]
        when = datetime(2026, 12, 7, 7, 59, tzinfo=timezone.utc)
        original = self.store.records()
        self.assertFalse(preview(self.store, rules, when)[0]["due"])
        due = preview(self.store, rules, when + timedelta(minutes=1))[0]
        self.assertTrue(due["due"])
        self.assertEqual(self.store.records(), original)
        prepare(self.store, plan, due["run_key"])
        self.assertEqual(preview(self.store, rules, when)[0]["run_id"], due["run_id"])
        with self.assertRaisesRegex(ValueError, "already has a run"):
            preview(self.store, [{**rules[0], "plan": pinned(b"changed")}], when)

    def test_native_profile_rejects_custom_perl_or_shell_options_before_dispatch(self):
        image = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ResolutionError, "requires explicit trusted legacy option evaluation"):
            resolve_plan(self.store, pack({"run.opt": Entry(0o644, b"export CC=$PRIVATE_CC\n")}), image, native_only=True)
        packet, _ = fixture()
        with self.assertRaisesRegex(ResolutionError, "custom comparison or filters require a qualified adapter"):
            resolve_plan(self.store, packet, image, native_only=True)
        self.assertEqual(self.store.records(), [])

    def test_short_worker_recovers_an_unconfirmed_automatic_removal(self):
        worker = DockerWorker("sha256:" + "0" * 64)
        child = subprocess.Popen([sys.executable, "-c", "print('completed')"], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT)
        with patch("cti.backends.docker.subprocess.Popen", return_value=child), \
                patch.object(worker, "cancel", side_effect=[False, True]) as remove:
            result = worker.run("test", "cleanup", ["/bin/true"], [], timeout=3)
        self.assertEqual(result, (0, b"completed\n", "exited"))
        self.assertEqual(remove.call_count, 2)


if __name__ == "__main__":
    unittest.main()
