"""Check persisted editor bookmarks and stale Classic redirects on private exports."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.api import APIError
from cti.classic_annotations import ClassicAnnotations
from cti.classic_details import ClassicDetails
from cti.classic_failures import ClassicFailures
from cti.classic_files import ClassicFiles
from cti.classic_navigation import export
from cti.classic_refresh import ClassicRefresh, initialize, refresh_snapshot
from cti.classic_schedules import ClassicSchedules
from lib.classic_failure_cgi import dispatch

EDITOR = "/v1/classic-annotations/demo"


class EditorScope(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.index = self.root / "navigation.json"
        definition = self.root / "definition.json"
        definition.write_text(json.dumps({
            "schema": "opencti.classic-definition/v1",
            "rows": [{"options": str(self.root / "suite.opt"), "view": view,
                      "days": ["fri"], "log": str(self.root / "VIEW/DAY/summary.log")}
                     for view in ("alpha", "beta")]}))
        self.schedule, self.seed = initialize(definition, self.root, ROOT / "conf/TestResultTypes.conf")
        for row in self.schedule["rows"]:
            log = Path(row["logs"]["fri"])
            log.parent.mkdir(parents=True)
            log.write_text("# END OF HEADER\n# TOTAL TESTS=1, PASS=0, FAIL=1, RUNNING=0\n"
                           "# Total Number of COMPILATION FAILURES = 1\ncase.c\n")
        refresh_snapshot(self.seed, (self.root,))
        row = self.schedule["rows"][0]
        self.selector = {"sched": self.schedule["schedule"], "opt": row["options"],
                         "view": row["view"], "day": "fri", "log": row["logs"]["fri"]}
        self.restart()
        links = export("http://127.0.0.1:8080", "demo", self.failures.files, ClassicDetails([], self.failures, ROOT))
        self.index.write_text(json.dumps(links))
        report = self.failures.resolve("/v1/classic-failures/demo", "old_log=1",).read()
        column = next(i for i, col in enumerate(report["columns"]) if col["day"] == "fri")
        href = next(row for row in report["rows"] if row["tag"] == "alpha")["cells"][column]["update"]
        self.saved = self.query(href)
        self.assertEqual(self.saved, self.redirect())
        self.entry, = self.editor.resolve(EDITOR, self.saved).read()["daily"]
        self.action = {"operation": "add", "mode": "selected", "pattern": "",
                       "comments": {self.entry["id"]: "alpha only"}}

    def restart(self):
        schedule, seed = self.root / "schedule.json", self.root / "failures.json"
        schedule.write_text(json.dumps(self.schedule))
        seed.write_text(json.dumps(self.seed))
        schedules = ClassicSchedules([f"demo={schedule}"], ROOT, None)
        self.failures = ClassicFailures([f"demo={seed}"], None, schedules, ROOT)
        self.failures.files = ClassicFiles([str(self.root)], schedules, self.failures)
        self.editor = ClassicAnnotations(self.failures, self.root)
        ClassicRefresh(self.failures, ["demo"], self.root)

    def query(self, href):
        self.assertNotIn(str(self.root), href)
        params = parse_qs(urlsplit(href).query)
        self.assertEqual(params.pop("schedule"), ["demo"])
        params.pop("report", None)
        self.assertRegex(params["bucket"][0], r"^[0-9a-f]{64}$")
        return urlencode(params, doseq=True)

    def redirect(self):
        # Continue using the old operator index after a restart.
        with patch.dict(os.environ, OPENCTI_NAVIGATION_FILE=str(self.index),
                        REQUEST_METHOD="GET", QUERY_STRING=urlencode(self.selector)):
            response = dispatch(ROOT, "update_known_failures")
        self.assertTrue(response.startswith("Status: 303"))
        return self.query(response.splitlines()[1].removeprefix("Location: "))

    def test_reorder_rebinds_the_same_bucket_and_requires_fresh_preview(self):
        original = self.editor.resolve(EDITOR + "/preview", self.saved).write(self.action)
        self.schedule["rows"].reverse()
        self.seed["buckets"].reverse()
        self.restart()
        for query in (self.saved, self.redirect()):
            view = self.editor.resolve(EDITOR, query).read()
            self.assertEqual(view["daily"], [self.entry])
            self.assertEqual(view["buckets"][1]["id"], view["bucket"])
            self.assertTrue(view["daily"][0]["bucket"].endswith(" / alpha"))
        apply = self.editor.resolve(EDITOR + "/apply", self.saved)
        with self.assertRaises(APIError) as exc:
            apply.write({**self.action, "review": original["review"]})
        self.assertEqual(exc.exception.status, 409)
        self.assertFalse(self.editor.paths["demo"].exists())
        fresh = self.editor.resolve(EDITOR + "/preview", self.redirect()).write(self.action)
        self.assertEqual(apply.write({**self.action, "review": fresh["review"]})["changed"], 1)
        saved, = json.loads(self.editor.paths["demo"].read_bytes())["annotations"]
        self.assertEqual(saved["log"], self.selector["log"])

    def test_changed_log_and_positional_bookmarks_cannot_read_preview_or_apply(self):
        original = self.editor.resolve(EDITOR + "/preview", self.saved).write(self.action)
        replacement = str(self.root / "alternate.log")
        self.schedule["rows"][0]["logs"]["fri"] = replacement
        self.seed["buckets"][0]["cells"]["fri"]["log"] = replacement
        self.restart()
        for query in (self.saved, self.redirect(), "bucket=0&day=fri", "bucket=&day=fri"):
            for op in ("", "/preview", "/apply"):
                with self.subTest(query=query, op=op), self.assertRaises(APIError) as exc:
                    route = self.editor.resolve(EDITOR + op, query)
                    if op:
                        review = {"review": original["review"]} if op == "/apply" else {}
                        route.write({**self.action, **review})
                    else:
                        route.read()
                self.assertEqual(exc.exception.status, 409)
                self.assertIn("bucket", str(exc.exception))
        self.assertFalse(self.editor.paths["demo"].exists())


if __name__ == "__main__":
    unittest.main()
