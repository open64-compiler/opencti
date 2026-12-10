"""Dashboard views expose the same logical test inventory before execution."""

from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from urllib.request import urlopen

from cti.demo_launch import TESTS as DEMO_TESTS
from cti.ingest import Batch
from cti.serve import make_server
from cti.store import Store
from validation.phase1.test_local_service import HTTPHarness


class OverviewRows(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.ids = []
        self.links = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr" and "data-test-id" in attrs:
            self.ids.append(attrs["data-test-id"])
        if tag == "a":
            self.links.append(attrs.get("href"))


class CatalogParityTests(HTTPHarness, unittest.TestCase):
    def page(self, server, query=""):
        host, port = server.server_address
        with urlopen(f"http://{host}:{port}/all-tests{query}", timeout=3) as response:
            self.assertEqual(response.status, 200)
            return response.read().decode()

    def test_registered_unrun_and_retained_cases_share_ids_with_submit_tests(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        primary = Store.create(root / "main")
        archive = Store.create(root / "archive")
        demo = Store.create(root / "demo")
        case = "Regression/Shared/old.c"
        unrun = "Regression/Retained/never.c"
        for store, label in ((primary, "Main history"), (archive, "Archive history")):
            batch = Batch()
            batch.add("campaign", ["results"], {"label": label})
            batch.add("run", ["results", "one"], {"label": "Historical run", "state": "completed"})
            # Old imports may contain an observed test without a friendly label.
            batch.add("test", ["results", case], {"label": label + " filename"})
            batch.add("test", ["results", unrun], {"label": "Never run"})
            batch.add("attempt", ["results", "one", case, "original"], {"status": "failed"})
            store.commit("history", batch.records, batch.objects)
        server = self.start_server(make_server(0, primary.root,
            overview_sources=[f"Archive={archive.root}"], demo_launch_state=demo.root))

        status, _, reply = self.call(server, "GET", "/v1/test-launch/catalog")
        self.assertEqual(status, 200)
        entries = {item["id"]: item for item in reply["data"]["tests"]}
        rows = OverviewRows(self.page(server))
        self.assertEqual(set(rows.ids), set(entries))
        self.assertEqual(rows.ids.count(case), 2)
        self.assertEqual({item["source"] for item in entries[case]["histories"]}, {0, 1})
        self.assertEqual(entries[unrun]["choices"], [])
        self.assertTrue(all(item in rows.ids for item in DEMO_TESTS))
        self.assertIn("/launch?" + urlencode({"test": case}), rows.links)

        registrations = self.page(server, "?source=catalog")
        self.assertEqual(set(OverviewRows(registrations).ids), set(DEMO_TESTS))
        scoped = self.page(server, "?source=1&" + urlencode({"q": case}))
        self.assertEqual(OverviewRows(scoped).ids, [case])
        self.assertIn("Archive history filename", scoped)
