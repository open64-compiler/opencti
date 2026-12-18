"""Check Classic schedule review against a disposable plan store with no workers."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.api import APIError
from cti.classic_launch import ClassicLaunch
from cti.classic_schedules import ClassicSchedules
from cti.native_catalog import PLAN, NATIVE_OPTIONS, pin_plan
from cti.store import Store
from cti.test_launcher import TestLauncher


class ScheduleLaunch(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="classic-start-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.store = Store.create(root / "results")
        registrations = []
        for name in ("nightly", "daily"):
            export = root / (name + ".json")
            export.write_text(json.dumps({
                "schema": "opencti.classic-schedule/v1", "schedule": str(root / (name + ".sched")),
                "title": name, "menu": {}, "rows": [], "defaults": {"old_log": False, "show_setup": False}}))
            registrations.append(f"{name}={export}")
        self.schedules = ClassicSchedules(registrations, ROOT, "https://classic.example.test")
        packet = b"isolated schedule review"
        self.plan = pin_plan(self.store, packet, {
            "schema": PLAN, "inputs_sha256": sha256(packet).hexdigest(), "options_reader": NATIVE_OPTIONS,
            "image_id": "sha256:" + "1" * 64, "tests": [{"id": "Regression/Case/a.c", "unit": "Regression/Case"}]})
        self.dispatch = ClassicLaunch(["nightly=" + self.plan["id"]], self.schedules.schedules, self.store)

    def test_stale_git_selection_is_rejected_before_mixed_batch_publication(self):
        with patch("cti.test_launcher.repository_tests", return_value={}), patch("cti.test_launcher.Thread"):
            launcher = TestLauncher(ROOT, self.store, [self.store], {})
        self.addCleanup(launcher.close)
        image = self.plan["image_id"]
        ordinary = self.plan["tests"][0]["id"]
        cases = ["Perf/One", "Perf/Two"]
        active = {}
        launcher.git_sources = type("Sources", (), {"active": lambda self: active})()

        def switch(test, revision):
            review = sha256(revision.encode()).hexdigest()
            packet = revision.encode()
            active[test] = {"unit": test, "review": review, "revision": revision}
            return pin_plan(self.store, packet, {
                "schema": PLAN, "inputs_sha256": sha256(packet).hexdigest(), "options_reader": NATIVE_OPTIONS,
                "image_id": image, "git_source": {"review": review}, "tests": [{"id": test, "unit": test}]})

        def selected(request):
            return launcher.selected_plans(launcher.launch_selection(request), launcher.available()[2])[0]

        def selection():
            tokens = sorted(row["choices"][0]["binding"] for row in launcher.catalog()["tests"] if row["id"] in cases)
            self.assertEqual(len(tokens), 2)
            return {"tests": [ordinary, *cases], "compiler": image,
                    "git_bindings": sha256("".join(tokens).encode()).hexdigest()}

        first, second = [switch(test, test) for test in cases]
        old = selection()
        self.assertEqual(set(selected(old)), {self.plan["id"], first["id"], second["id"]})
        newer = switch(cases[1], "updated second case")
        snapshot = self.store.records()
        for request in (old, {"compiler": image, "tests": [ordinary, *cases]}):
            with self.assertRaises(APIError) as error:
                launcher.submit({"request_id": "a" * 32, **request})
            self.assertEqual(error.exception.code, "enrollment_changed")
        self.assertEqual(snapshot, self.store.records())
        self.assertEqual(set(selected(selection())), {self.plan["id"], first["id"], newer["id"]})
        self.assertEqual(set(selected({"compiler": image, "tests": [ordinary]})), {self.plan["id"]})

    def test_only_bound_schedule_links_to_submit_tests(self):
        def start(name):
            route = self.schedules.resolve("/v1/classic-schedules/" + name, "", start=self.dispatch.href)
            return route.read()["links"]["start"]

        self.assertEqual(start("nightly"), "/launch?classic=nightly")
        self.assertTrue(start("daily").startswith("https://classic.example.test/cgi-bin/start_tests.cgi?"))

    def test_review_has_no_writer_or_user_supplied_launch_destination(self):
        presets = {}
        self.dispatch.add_presets(presets)
        with patch("cti.test_launcher.repository_tests", return_value={}):
            launcher = TestLauncher(ROOT, self.store, [self.store], {}, presets, catalog_only=True)
        self.addCleanup(launcher.close)
        baseline = self.store.records()
        path = "/v1/classic-launch/nightly"
        review = self.dispatch.resolve(path, "", launcher)
        self.assertIsNone(review.write)
        self.assertEqual(review.read()["plan_id"], self.plan["id"])
        self.assertIsNone(self.dispatch.resolve("/v1/classic-launch/daily", "", launcher))
        for field in ("launch_machine", "user_id", "email_id", "sched", "tests", "plan"):
            with self.assertRaises(APIError) as error:
                self.dispatch.resolve(path, field + "=other", launcher)
            self.assertEqual(error.exception.status, 400)
        launcher.presets.clear()
        with self.assertRaises(APIError) as error:
            review.read()
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.store.records(), baseline)


if __name__ == "__main__":
    unittest.main()
