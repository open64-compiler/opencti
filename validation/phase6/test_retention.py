"""Exercise result ordering and pruning with disposable retained stores."""

from datetime import date
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from cti.api import APIError
from cti.catalog import Catalog
from cti.ingest import Batch, row
from cti.records import identity
from cti.retention import Retention
from cti.run_matrix import matrix_rows
from cti.serve import make_server
from cti.store import Store, sha256
from cti.test_launcher import TICKET, TestLauncher
from validation.phase1.test_local_service import HTTPHarness


class RetentionTests(HTTPHarness, unittest.TestCase):
    campaign = "open64-revisions:fixture"
    test = "CUDA/kernel"
    before = {"before": "2025-01-05"}

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.create(self.root / "state")
        self.store.commit("setup", [row("campaign", [self.campaign], {"label": "CUDA"}),
                                    row("test", [self.campaign, self.test], {"label": self.test})])
        self.retention = Retention(self.store)

    def add_run(self, name, day, *, clock="10:00", status="passed", state="completed", files=None,
                scope=None, **fields):
        run = [self.campaign, name]
        attempt = run + [self.test, "original"]
        batch = Batch()
        batch.add("run", run, {"label": name, "started_at": f"2025-01-{day:02d}T{clock}" if day else None,
                               "state": state, "totals": [1, int(status == "passed"), int(status == "failed")],
                               **fields})
        batch.add("attempt", attempt, {"label": self.test, "status": status, "launch_comparison": scope})
        if files:
            batch.artifact(attempt, files)
        self.store.commit(name, batch.records, batch.objects)
        return run, attempt

    def test_matrix_keeps_newest_seven_columns_and_places_undated_last(self):
        for day in range(1, 10):
            self.add_run(f"run-{day}", day)
        newer, _ = self.add_run("later-same-day", 9, clock="11:00")
        self.add_run("undated", None)
        sources = [("Primary", lambda: Catalog(self.store))]
        columns, rows = matrix_rows(sources)
        self.assertEqual(columns, [date(2025, 1, day) for day in range(9, 2, -1)] + [None])
        self.assertEqual(rows[0][3][columns[0]][1]["id"], identity("run", newer))
        columns, _ = matrix_rows(sources, by_time=True)
        self.assertEqual([(when.day, when.hour) for when in columns[:-1]],
                         [(9, 11), (9, 10), (8, 10), (7, 10), (6, 10), (5, 10), (4, 10)])
        self.assertIsNone(columns[-1])

    def test_apply_keeps_shared_objects_and_evidence_retained_by_other_runs(self):
        unique, shared = b"old log", b"shared log"
        old, _ = self.add_run("obsolete", 1, files={"unique": unique, "shared": shared})
        self.add_run("recent", 8, files={"shared": shared})
        self.add_run("prior-pass", 2, scope="comparable")
        failed, _ = self.add_run("recent-regression", 8, status="failed", scope="comparable")
        self.add_run("approved", 2)
        self.add_run("active", 1, state="running")
        self.add_run("undated", None)
        self.add_run("replay-parent", 2)
        self.add_run("replay", 8, rerun_of=identity("run", [self.campaign, "replay-parent"]))
        _, debug = self.add_run("debugged", 1, status="failed", scope="debug")
        self.store.commit("protected", [row("annotation", [self.campaign], {"revision": "approved"}),
                                         row("session", debug + ["debugger"], {})])
        failed_id = identity("run", failed)
        self.assertIn(failed_id, Catalog(self.store).run_regressions)

        backup = self.store.export(self.root / "backup")
        original = self.store.records()
        before_head = (self.store.root / "head.json").read_bytes()
        report = self.retention.preview(self.before)
        self.assertEqual((report["runs"], report["objects"], report["bytes"]), (1, 1, len(unique)))
        self.assertEqual(report["samples"][0]["id"], identity("run", old))
        self.assertEqual((self.store.root / "head.json").read_bytes(), before_head)
        request = {**self.before, "preview_id": report["preview_id"]}
        self.assertEqual(self.retention.apply(request), report)
        self.assertFalse(self.store.object_file(sha256(unique)).exists())
        self.assertEqual(self.store.read_object(sha256(shared)), shared)
        self.assertEqual(backup.records(), original)
        remaining = self.store.records()
        self.assertNotIn("obsolete", [item["key"][1] for item in remaining if len(item["key"]) > 1])
        self.assertIn(failed_id, Catalog(self.store).run_regressions)
        self.assertEqual(self.retention.apply(request), report)
        restored = self.store.export(self.root / "restored")
        self.store.recover()
        self.assertEqual(restored.records(), remaining)

    def test_retained_rerun_and_pending_submission_preserve_their_originals(self):
        _, original = self.add_run("original", 1)
        _, pending = self.add_run("pending-original", 1)
        retained, _ = self.add_run("rerun", 8)
        attempt = [*retained, self.test, "original"]
        current = next(r for r in self.store.records() if r["kind"] == "attempt" and r["key"] == attempt)
        ticket = "riscv-ssh-job:" + "a" * 32
        self.store.commit("lineage", [
            {**current, "version": 2, "data": {**current["data"], "rerun_of_attempt": identity("attempt", original)}},
            row("annotation", [ticket], {"state": "queued",
                "request": {"cases": [{"original_attempt": identity("attempt", pending)}]}}),
        ])
        self.add_run("unreferenced", 1)
        report = self.retention.preview(self.before)
        self.assertEqual(report["runs"], 1)
        self.assertEqual(report["samples"][0]["id"], identity("run", [self.campaign, "unreferenced"]))

    def test_stale_preview_and_interrupted_cleanup(self):
        raw = b"remove after authoritative checkpoint"
        old, _ = self.add_run("obsolete", 1, files={"log": raw})
        report = self.retention.preview(self.before)
        self.add_run("newer", 8)
        request = {**self.before, "preview_id": report["preview_id"]}
        with self.assertRaises(APIError) as changed:
            self.retention.apply(request)
        self.assertEqual(changed.exception.status, 409)
        self.assertEqual(self.store.read_object(sha256(raw)), raw)

        report = self.retention.preview(self.before)
        request["preview_id"] = report["preview_id"]
        original = self.store.records()
        with patch("cti.retention.atomic_write", side_effect=OSError("interrupted before publishing")):
            with self.assertRaises(APIError):
                self.retention.apply(request)
        self.assertEqual(self.store.records(), original)
        with patch("cti.retention.cleanup", side_effect=OSError("interrupted after publishing")):
            with self.assertRaises(APIError) as interrupted:
                self.retention.apply(request)
        self.assertEqual(interrupted.exception.status, 503)
        self.assertNotIn(identity("run", old), Catalog(self.store).items["run"])
        self.assertTrue(self.store.object_file(sha256(raw)).exists())
        self.add_run("after-restart", 9)
        self.assertEqual(self.retention.apply(request), report)
        self.assertFalse(self.store.object_file(sha256(raw)).exists())
        self.store.recover()

    def test_pruned_web_submission_preserves_idempotency_without_keeping_packet(self):
        ticket = "1" * 32
        key = f"web-{ticket}-1"
        run, _ = self.add_run(key, 1)
        batch = Batch()
        packet = batch.data(b"remote inputs")
        batch.add("annotation", [TICKET + ticket], {"selection": {"compiler": "CUDA"},
                  "jobs": [{"run_id": identity("run", run), "run_key": key, "packet": packet}]}, [packet])
        self.store.commit(TICKET + ticket, batch.records, batch.objects)
        report = self.retention.preview(self.before)
        self.retention.apply({**self.before, "preview_id": report["preview_id"]})
        self.assertFalse(self.store.object_file(packet).exists())
        launcher = TestLauncher(self.root, self.store, [], {}, demo=True)
        self.addCleanup(launcher.close)
        with self.assertRaises(APIError) as missing:
            launcher.status(ticket)
        self.assertEqual(missing.exception.status, 410)
        self.assertEqual(launcher.recent(), [])

    def test_retention_http_requires_browser_intent_and_pages_link_to_it(self):
        self.add_run("obsolete", 1)
        server = self.start_server(make_server(0, self.store.root))
        policy = server.intent_policy
        endpoint = "/v1/admin/retention/preview"
        content = {"Content-Type": "application/json"}
        browser = {**content, "Authorization": "Bearer " + policy.browser_token,
                   "Origin": policy.origin, "X-CTI-Intent": policy.browser_intent}
        for headers, expected in ((content, 401), ({**browser, "Origin": "https://elsewhere.example"}, 403),
                                  (browser, 200)):
            status, _, body = self.call(server, "POST", endpoint, headers, json.dumps(self.before))
            self.assertEqual(status, expected)
        self.assertEqual(body["data"]["runs"], 1)
        connection = HTTPConnection(*server.server_address, timeout=3)
        self.addCleanup(connection.close)
        for path, text in (("/run-matrix", b'href="/admin/retention"'),
                           ("/admin/retention", str(self.store.root).encode())):
            connection.request("GET", path)
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, 200, (path, data))
            self.assertIn(text, data)
