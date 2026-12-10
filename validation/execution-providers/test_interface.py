"""Exercise common operations without starting a real compiler or Docker daemon."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti.execution_providers import WebQueueProvider
from cti.ingest import ROOT
from cti.native_catalog import resolve_plan
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.test_launcher import LOCAL, TestLauncher


class NativeProviderTests(unittest.TestCase):
    def test_queued_cancellation_and_collection_use_the_same_durable_ticket(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = Store.create(Path(temporary.name) / "store")
        entries = {
            "run.opt": Entry(0o644, b"export SELECTIONS=Regression/Fixture\nexport CC=/opt/open64/bin/opencc\n"),
            "groups/Regression/Fixture/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\nOUTPUT_COMPARE=false\n"),
            "groups/Regression/Fixture/Src/case.c": Entry(0o644, b"int main(void) {return 0;}\n"),
        }
        image = "sha256:" + "f" * 64
        with patch("cti.native_catalog.DockerWorker.preflight"):
            resolve_plan(store, pack(entries), image, native_only=True)
        with patch.object(TestLauncher, "work"):
            launcher = TestLauncher(ROOT, store, [store], {})
        self.addCleanup(launcher.close)
        provider = WebQueueProvider("local-docker", LOCAL, launcher)
        self.assertTrue(provider.capabilities()["operations"]["cancel"])

        ticket = "a" * 32
        selection = {"request_id": ticket, "machine": "local", "compiler": image,
                     "tests": ["Regression/Fixture/case.c"]}
        first = provider.submit(selection)
        self.assertEqual(first, provider.submit(selection))
        self.assertEqual(first["state"], "queued")
        self.assertEqual(provider.collect(ticket)["state"], "pending")
        cancel = provider.cancel(ticket)
        self.assertEqual(cancel["state"], "cancelling")
        self.assertEqual(provider.cancel(ticket), cancel)
        with patch("cti.native_harness.DockerWorker.preflight") as preflight:
            launcher.work_once(LOCAL)
        preflight.assert_not_called()

        status = provider.query(ticket)
        receipt = provider.collect(ticket)
        self.assertEqual(status["id"], first["id"])
        self.assertEqual(status["children"][0]["run_id"], first["children"][0]["run_id"])
        self.assertTrue(status["children"][0]["cancel_requested"])
        self.assertEqual(receipt["children"][0]["attempts"][0]["verdict"], "cancelled")
        self.assertEqual(receipt["state"], "partial")
        self.assertEqual(provider.collect(ticket), receipt)
