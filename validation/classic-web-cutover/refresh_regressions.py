"""Exercise a private weekday refresh using disposable Classic logs and exports."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.api import APIError
from cti.classic_annotations import ClassicAnnotations
from cti.classic_failures import ClassicFailures
from cti.classic_files import ClassicFiles
from cti.classic_refresh import ClassicRefresh, initialize, refresh, refresh_snapshot
from cti.classic_schedules import ClassicSchedules
from lib.classic_exports import log_bucket
from lib.cti_artifacts import MAX_BYTES

REPORT = "/v1/classic-failures/demo"
COUNTS = "# TOTAL TESTS=2, PASS=0, FAIL=2, RUNNING=0\n"
SECTION = "# Total Number of COMPILATION FAILURES = 2\n"
CASES = "a.c\nb.c\n"
OLD = "Error: OLD exception"
NEW = "Error: NEW exception"


class RefreshRegressions(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="classic-refresh-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.log = self.root / "mon" / "summary.log"
        self.log.parent.mkdir()
        self.header = f"# TEST_WORK_DIR --> {self.work}\n# END OF HEADER\n"
        self.log.write_text(self.header + COUNTS + SECTION + CASES)
        definition = self.root / "definition.json"
        self.schedule = self.root / "schedule.json"
        self.seed = self.root / "seed.json"
        definition.write_text(json.dumps({
            "schema": "opencti.classic-definition/v1",
            "rows": [{"options": str(self.root / "suite.opt"), "log": str(self.root / "DAY/summary.log"),
                      "days": ["mon"]}]}))
        schedule, data = initialize(definition, self.root, ROOT / "conf/TestResultTypes.conf")
        refresh_snapshot(data, (self.root,))
        data["annotations"] = [{
            "test": "a.c", "log": str(self.log), "type": "COMPILATION FAILURES",
            "code": "CF", "message": OLD, "comment": "Old bug", "date": "12/17", "has_message": True}]
        self.seed.write_text(json.dumps(data))
        self.original = self.seed.read_bytes()
        self.schedule.write_text(json.dumps(schedule))
        schedules = ClassicSchedules([f"demo={self.schedule}"], ROOT, None)
        self.failures = ClassicFailures([f"demo={self.seed}"], None, schedules, ROOT)
        self.failures.files = ClassicFiles([str(self.root)], schedules, self.failures)
        ClassicAnnotations(self.failures, self.root)
        self.service = ClassicRefresh(self.failures, ["demo"], self.root)
        self.action = self.service.resolve(REPORT + "/refresh", "")
        self.publish()
        self.saved = self.service.current("demo")[0]

    def tearDown(self):
        self.assertEqual(self.seed.read_bytes(), self.original)

    def publish(self):
        return self.action.write({"day": "mon", "force": True,
                                  "revision": self.service.revision(self.failures.snapshot("demo"))})

    def visible(self):
        page = self.failures.resolve(REPORT, "old_log=1&filterout=KF").read()
        return {item["test"]: item["message"] for row in page["rows"] for cell in row["cells"]
                if cell for item in cell["failures"]}

    def assert_blocked(self, code):
        before = self.saved.read_bytes()
        with self.assertRaises(APIError) as raised:
            self.publish()
        self.assertEqual((raised.exception.status, raised.exception.code), (409, code))
        self.assertEqual(self.saved.read_bytes(), before)

    def test_linked_diagnostic_matches_classic_and_stays_in_its_workspace(self):
        payload = self.work / "saved diagnostic"
        payload.write_text(NEW + "\n")
        link = self.work / "a.err"
        link.symlink_to(payload.name)
        original = log_bucket(self.log, self.work, 0, True)["a.c"]
        self.assertEqual(original["ERR_MSG"], NEW)
        self.publish()
        self.assertEqual(self.visible()["a.c"], NEW)
        self.assertTrue(link.is_symlink())
        self.assertEqual(payload.read_text(), NEW + "\n")

    def test_escape_and_unsafe_targets_remain_unreadable(self):
        # A sibling under the registered artifact root is still outside this run.
        outside = self.root / "other-work"
        outside.mkdir()
        secret = outside / "secret"
        secret.write_text(OLD + "\n")
        (self.work / "escape").symlink_to(outside)
        os.mkfifo(self.work / "named-pipe")
        link = self.work / "a.err"
        for target in (secret, "escape/secret", "named-pipe", "a.err", "missing"):
            with self.subTest(target=target):
                link.symlink_to(target)
                self.publish()
                self.assertEqual(self.visible()["a.c"], "")
                link.unlink()
        self.assertEqual(secret.read_text(), OLD + "\n")

    def test_late_updated_and_removed_diagnostics_with_identical_summary(self):
        before = self.log.read_bytes()
        self.assertIn("a.c", self.visible())
        path = self.work / "a.err"
        path.write_text(OLD + "\n")
        self.publish()
        self.assertNotIn("a.c", self.visible())
        path.write_text(NEW + "\n")
        self.publish()
        self.assertEqual(self.visible()["a.c"], NEW)
        path.unlink()
        self.publish()
        self.assertEqual(self.visible()["a.c"], NEW)
        self.assertEqual(self.log.read_bytes(), before)

    def test_large_diagnostic_matches_classic(self):
        with (self.work / "a.err").open("wb") as output:
            output.write((b"#" * 1023 + b"\n") * (MAX_BYTES // 1024 + 1))
            output.write((NEW + "\n").encode())
        original = log_bucket(self.log, self.work, 0, True)["a.c"]
        self.assertEqual(original["ERR_MSG"], NEW)
        self.publish()
        self.assertEqual(self.visible()["a.c"], NEW)

    def test_oversized_line_fragments_are_not_separate_errors(self):
        (self.work / "a.err").write_text("#" * 131072 + OLD + "\n" + NEW + "\n")
        self.publish()
        self.assertEqual(self.visible()["a.c"], NEW)

    def test_incomplete_sections_and_inconsistent_totals_preserve_the_report(self):
        partial = SECTION + "a.c\n"
        for candidate in (
            partial, partial + "# Total Number of EXECUTION FAILURES = 1\nb.c\n",
            partial + "# End Time was Tuesday\nunexpected.c\n",
            "# Total Number of PASSES = 2\nonly.c\n" + SECTION + CASES,
            "# Total Number of COMPILATION FAILURES =\n" + CASES,
            COUNTS.replace("FAIL=2", "FAIL=1") + SECTION + CASES,
            COUNTS.replace("RUNNING=0", "RUNNING=1") + SECTION + CASES,
            COUNTS + "# Total Number of PASSES = 1\nextra.c\n" + SECTION + CASES,
            COUNTS + SECTION + "a.c\na.c\n",
        ):
            with self.subTest(candidate=candidate):
                self.log.write_text(self.header + candidate)
                self.assert_blocked("classic_log_incomplete")
        self.log.write_text(self.header + SECTION + CASES)
        self.assertEqual(self.publish()["failure_rows"], 2)
        self.assertEqual(set(self.visible()), {"a.c", "b.c"})
        # Classic suppresses the PASSES section when CTI_REPORT_PASSES is off.
        self.log.write_text(self.header + "# TOTAL TESTS=4, PASS=1, FAIL=2, RUNNING=1\n" + SECTION + CASES)
        self.assertEqual(self.publish()["failure_rows"], 2)

    def test_invalid_rerun_path_preserves_both_publication_paths(self):
        bad = self.work / "rerun.thing\t1.log"
        bad.write_text("rerun\n")
        self.assert_blocked("classic_refresh_invalid")
        before = self.saved.read_bytes()
        with self.assertRaises(ValueError):
            refresh(self.schedule, self.seed, self.saved, (self.root,))
        self.assertEqual(self.saved.read_bytes(), before)
        self.assertEqual(set(self.visible()), {"a.c", "b.c"})
        bad.unlink()
        self.publish()
        self.assertEqual(self.saved.read_bytes(), before)

    def test_read_and_repair_previously_invalid_private_snapshot(self):
        before = self.saved.read_bytes()
        invalid = json.loads(before)
        invalid["buckets"][0]["cells"]["mon"]["reruns"] = [str(self.work / "rerun.bad\t1.log")]
        old = json.loads(before)
        old["schema"] = "opencti.classic-failures/v1"
        del old["codes"], old["annotations"]
        for item in old["buckets"][0]["cells"]["mon"]["failures"]:
            del item["has_message"]
        for raw in (json.dumps(invalid).encode(), b"{", json.dumps(old).encode()):
            with self.subTest(prefix=raw[:16]):
                self.saved.write_bytes(raw)
                self.assertEqual(set(self.visible()), {"a.c", "b.c"})
                self.assertEqual(self.saved.read_bytes(), raw)
                self.publish()
                self.assertEqual(self.saved.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
