"""End-to-end checks against the retained Phase 0 inputs and local loader."""

from http.client import HTTPConnection
from io import BytesIO
import json
import os
import shutil
from pathlib import Path
import tarfile
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from cti.catalog import Catalog, identity
from cti.ingest import PHASE0, archive_files, import_phase0, row
from cti.records import StoreError
from cti.serve import make_server
from cti.store import Store, sha256
from tools.cti_session.dashboard import Registry


class BrowseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store.create(self.root / "state")
        self.assertEqual(import_phase0(self.store), [1, 2, 3])
        self.catalog = Catalog(self.store)

    def server(self, bindings=None, **kwargs):
        server = make_server(0, self.store.root, bindings, **kwargs)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def call(self, server, method, path, headers=None):
        with_connection = HTTPConnection(*server.server_address, timeout=4)
        try:
            with_connection.request(method, path, headers=headers or {})
            result = with_connection.getresponse()
            return result.status, dict(result.getheaders()), result.read()
        finally:
            with_connection.close()

    def data(self, server, path):
        status, _, body = self.call(server, "GET", path)
        self.assertEqual(status, 200, body)
        return json.loads(body)["data"]

    def by_fixture(self, fixture):
        return next(item for item in self.catalog.ordered["attempt"] if item.get("fixture") == fixture)

    def test_repeat_import_and_completed_comparison_are_exact(self):
        initial = self.store.records()
        self.assertEqual(import_phase0(self.store), [1, 2, 3])
        self.assertEqual(initial, self.store.records())
        server = self.server()
        runs = []
        for campaign in ("alpha", "beta"):
            cid = identity("campaign", [campaign])
            page = self.data(server, "/v1/runs?campaign=" + cid)
            first, partial, previous = page["items"]
            self.assertEqual((first["totals"], previous["totals"]), ([5, 2, 3], [5, 3, 2]))
            self.assertEqual((partial["totals"], partial["raw_counts"], partial["state"]),
                             (None, [-1, 1, 0, 0], "incomplete"))
            runs.append(([first["totals"], previous["totals"]]))
            current = self.data(server, "/v1/attempts?run=" + first["id"])["items"]
            before = self.data(server, "/v1/attempts?run=" + previous["id"])["items"]
            self.assertFalse({row["id"] for row in before} & {row["id"] for row in current})
            by_name = {row["label"]: row for row in current}
            self.assertEqual([by_name[name]["category"] for name in ("B.c", "C.c", "D.c")],
                             ["known", "unchanged", "new"])
            self.assertEqual((by_name["E.c"]["expected_rejection"], by_name["E.c"]["status"]), (True, "passed"))
            query = "/v1/attempts?run=" + first["id"]
            first_page = self.data(server, query + "&limit=2&sort=label")
            next_page = self.data(server, query + "&limit=2&offset=2&sort=label")
            self.assertEqual(first_page["next_offset"], 2)
            self.assertEqual([x["label"] for x in first_page["items"] + next_page["items"]], ["A.c", "B.c", "C.c", "D.c"])
            self.assertEqual(self.data(server, query + "&include=known&exclude=known")["total"], 0)
            self.assertEqual(self.call(server, "GET", query + "&limit=101")[0], 400)
        self.assertEqual([sum(r[i][2] for r in runs) for i in (0, 1)], [6, 4])

    def test_all_tests_tracks_comparable_runs_and_links_to_each_store(self):
        other = Store.create(self.root / "other")
        import_phase0(other)
        server = self.server(overview_sources=(f"& Other={other.root}",))
        key = ["alpha", "current", "Regression/Reference/D.c", "original"]
        attempt_id = identity("attempt", key)
        run_id = identity("run", key[:2])
        url = f"/sources/1/?run={run_id}#attempt-{attempt_id}"

        status, _, before = self.call(server, "GET", "/all-tests?source=1&q=alpha&trend=regression")
        self.assertEqual(status, 200)
        self.assertIn(url.encode(), before)
        self.assertIn(b"&amp; Other", before)
        self.assertIn(b"Passed", before)
        self.assertNotIn(b"beta", before)
        self.assertEqual(self.data(server, f"/sources/1/v1/attempts/{attempt_id}")["status"], "failed")
        self.assertEqual(self.call(server, "POST", f"/sources/1/v1/attempts/{attempt_id}/session")[0], 404)

        other.commit("later", [
            row("run", ["alpha", "later"], {"label": "later", "order": 4, "state": "completed"}),
            row("attempt", ["alpha", "later", key[2], "original"], {
                "label": "D.c", "status": "passed", "category": "passed", "raw_tag": "SuccessExec",
            }),
        ])
        status, _, after = self.call(server, "GET", "/all-tests?source=1&q=alpha&trend=fixed")
        self.assertEqual(status, 200)
        self.assertIn(url.encode(), after)
        self.assertIn(b"Failed", after)
        self.assertIn(b"Passed", after)
        self.assertEqual(self.call(server, "GET", "/all-tests?source=0&q=alpha&trend=regression")[0], 200)

    def test_all_tests_leaves_incomplete_and_changed_input_runs_unclassified(self):
        campaign = "regression"
        test = "suite/compile.c"
        records = [row("campaign", [campaign], {"label": "Regression"}),
                   row("test", [campaign, test], {"label": test}),
                   row("test", [campaign, "suite/unrun.c"], {"label": "unrun.c"})]
        for name, suite, state, status, tag in (
                ("baseline", "old", "completed", "passed", "SuccessExec"),
                ("new-input", "new", "completed", "failed", "DiffPgmOut"),
                ("interrupted", "new", "incomplete", "passed", "SuccessExec")):
            key = [campaign, name]
            records.extend((row("run", key, {"label": name, "state": state, "suite_sha256": suite}),
                            row("attempt", key + [test, "original"], {"label": test, "status": status, "raw_tag": tag})))
        self.store.commit("setup-overview", records[:-2])
        rows = {item[0]: item[2:] for item in Catalog(self.store).test_overview}
        self.assertEqual(rows[test][0], "incomparable")
        self.assertIsNone(rows[test][2])
        self.assertEqual(rows["unrun.c"], ("unrun", None, None))

        self.store.commit("interrupted-overview", records[-2:])
        rows = {item[0]: item[2:] for item in Catalog(self.store).test_overview}
        self.assertEqual(rows[test][0], "incomplete")
        self.assertEqual(rows[test][2]["raw_tag"], "DiffPgmOut")

    def test_rerun_has_a_separate_identity_in_the_same_run(self):
        original = ["alpha", "current", "Regression/Reference/B.c", "original"]
        old_id = identity("attempt", original)
        new = original[:3] + ["retry-1"]
        self.store.commit("separate-attempt", [row("attempt", new, {
            "label": "B.c", "status": "passed", "category": "passed", "raw_tag": "SuccessExec",
        })])
        server = self.server()
        old = self.data(server, "/v1/attempts/" + old_id)
        rerun = self.data(server, "/v1/attempts/" + identity("attempt", new))
        self.assertEqual((old["raw_tag"], rerun["raw_tag"]), ("CompileErr", "SuccessExec"))
        self.assertNotEqual(old["id"], rerun["id"])

    def test_ft11_controls_keep_verdict_and_process_status_separate(self):
        rows = self.catalog.ordered["attempt"]
        anchor = next(row for row in rows if row.get("raw_tag") == "FutureResultV99")
        self.assertEqual(anchor["status"], "unmapped")
        self.assertTrue(any(row["status"] == "missing" for row in rows))
        self.assertTrue(any(row["status"] == "incomplete_unit" for row in rows))
        self.assertTrue(any(row["status"] == "cancelled" for row in rows))
        self.assertTrue(any(row["status"] == "failed" and row.get("launcher_returncode") == 0 for row in rows))

    def test_inspected_bundle_and_byte_ranges(self):
        server = self.server()
        for fixture in ("FT01", "FT02", "FT03", "FT18", "FT19"):
            attempt = self.by_fixture(fixture)
            base = "/v1/attempts/" + attempt["id"]
            manifest = self.data(server, base + "/artifacts")
            preserved = self.data(server, base + "/preservation")
            self.assertEqual(preserved["replay_state"], "inspection_only")
            if fixture == "FT18":
                self.assertTrue(preserved["mounts"])
            status, _, body = self.call(server, "GET", base + "/bundle")
            self.assertEqual(status, 200)
            with ZipFile(BytesIO(body)) as bundle:
                stored = json.loads(bundle.read("manifest.json"))
                self.assertEqual(stored["entries"], manifest["entries"])
                self.assertTrue(stored["requirements"])
                for entry in stored["entries"]:
                    if entry["sha256"] is not None:
                        self.assertEqual(sha256(bundle.read("files/" + entry["path"])), entry["sha256"])
        crash = self.by_fixture("FT19")
        self.assertEqual((crash["diagnostic_signal"], crash["process_signal"]), ("SIGSEGV", "SIGILL"))
        artifact = next(entry for entry in manifest["entries"] if entry["path"] == "compiler.stderr")
        endpoint = "/v1/artifacts/" + artifact["sha256"]
        status, headers, body = self.call(server, "GET", endpoint, {"Range": "bytes=0-3"})
        self.assertEqual((status, len(body)), (206, 4))
        self.assertTrue(headers["Content-Range"].startswith("bytes 0-3/"))
        self.assertEqual(self.call(server, "GET", endpoint, {"Range": "bytes=999999999-"} )[0], 416)

    def test_no_path_or_link_can_bypass_the_object_boundary(self):
        server = self.server()
        for path in ("/v1/artifacts/short", "/v1/artifacts/" + "0"*64, "/v1/artifacts/%2e%2e%2foutside"):
            self.assertEqual(self.call(server, "GET", path)[0], 404)
        digest = next(iter(self.catalog.objects))
        artifact = self.store.object_file(digest)
        saved = artifact.read_bytes()
        artifact.unlink()
        outside = self.root / "outside"
        outside.write_bytes(saved)
        for make_link in (lambda: artifact.symlink_to(outside), lambda: os.link(outside, artifact)):
            make_link()
            status, _, result = self.call(server, "GET", "/v1/artifacts/" + digest)
            self.assertEqual(status, 409)
            self.assertEqual(json.loads(result)["error"]["code"], "artifact_unavailable")
            self.assertEqual(outside.read_bytes(), saved)
            artifact.unlink()

    def test_session_route_checks_intent_and_revalidates_registered_capture(self):
        attempt_id = self.by_fixture("FT18")["id"]
        spec = PHASE0 / "legacy/evidence/ft18-001/portable-kit/session.json"
        isolated = self.root / "capsule"
        isolated.mkdir()
        shutil.copytree(spec.parent, isolated, dirs_exist_ok=True)
        registry = Registry(self.root / "registry")
        record = registry.register(SimpleNamespace(
            capture=None, spec=isolated / "session.json", label="FT18", test=None, log=None,
            dashboard_url=None, session_state=self.root / "sessions", inspection_only=False,
            image_archive=None,
        ))
        config = self.root / "bindings.json"
        config.write_text(json.dumps({"registry": str(registry.root), "bindings": {attempt_id: record["id"]}}))
        server = self.server(config)
        policy = server.intent_policy
        path = "/v1/attempts/" + attempt_id + "/session"
        browser = {"Authorization": "Bearer " + policy.browser_token, "Origin": policy.origin,
                   "X-CTI-Intent": policy.browser_intent}
        before = (self.store.root / "head.json").read_bytes()
        with patch("tools.cti_session.dashboard.subprocess.run") as native_launch:
            native_launch.return_value = SimpleNamespace(stdout="71\n")
            for method, headers, expected in (
                ("GET", browser, 405), ("HEAD", browser, 405), ("POST", {}, 401),
                ("POST", {**browser, "Origin": "https://example.org"}, 403),
                ("POST", {**browser, "X-CTI-Intent": "wrong"}, 403),
            ):
                self.assertEqual(self.call(server, method, path, headers)[0], expected)
            native_launch.assert_not_called()
            status, _, body = self.call(server, "POST", path, browser)
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)["data"]["terminal_window"], "71")
            native_launch.assert_called_once()
            arguments = native_launch.call_args.args[0]
            self.assertIn(record["id"], arguments[-1])
            self.assertEqual(record["cwd"], "/capture/original/work/Regression/FT03")
            native_launch.reset_mock()
            (isolated / "session.json").write_text("{}")
            self.assertEqual(self.call(server, "POST", path, browser)[0], 409)
            native_launch.assert_not_called()
        self.assertEqual((self.store.root / "head.json").read_bytes(), before)


class ArchiveTests(unittest.TestCase):
    def test_archive_does_not_materialize_unsafe_members(self):
        for name, kind in (("../sentinel", tarfile.REGTYPE), ("symbolic", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE)):
            stream = BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                member = tarfile.TarInfo(name)
                member.type = kind
                member.linkname = "/outside"
                archive.addfile(member)
            with self.assertRaises(StoreError):
                archive_files(stream.getvalue())


if __name__ == "__main__":
    unittest.main()
