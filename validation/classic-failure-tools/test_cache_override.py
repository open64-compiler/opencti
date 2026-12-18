"""Exercise cache overrides on a disposable copy of the Perl failure report."""
import json
import os
from pathlib import Path
import runpy
import shutil
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode

from lib.classic_data import perl_literal, read_cache

ROOT = Path(__file__).resolve().parents[2]
ANNOTATIONS = runpy.run_path(str(ROOT / "validation/classic-annotations/check.py"))
REFERENCE = ANNOTATIONS["REFERENCE"]
REPORT = "show-failures.cgi"


class CacheOverride(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="cti-report-")
        self.addCleanup(folder.cleanup)
        self.epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
        self.site, self.env, self.cases, self.target, self.source, self.known = ANNOTATIONS["deployment"](
            Path(folder.name).resolve(), self.epoch)
        self.env.update(PYTHONPATH=str(ROOT), CTI_LEGACY_ARTIFACT_ROOTS=str(self.cases))
        importer = "bin/www/import_known_failures.py"
        shutil.copy2(ROOT / importer, self.site / importer)
        self.archive = self.cases / "alternate"
        shutil.copytree(self.known.parent, self.archive)

    def snapshot(self):
        return {p.relative_to(self.cases): (p.stat().st_mtime_ns, p.read_bytes())
                for p in self.cases.rglob("*") if p.is_file()}

    def report(self, **fields):
        return REFERENCE["request"](self.site, self.env, REPORT,
                                    {"sched": self.target, "old_log": "OK", "known_failures": 1, **fields})

    def post(self, query="", **fields):
        body = urlencode({"from_schedule": self.source, "to_schedule": self.target, **fields})
        env = {**self.env, "REQUEST_METHOD": "POST", "QUERY_STRING": query, "SERVER_NAME": "localhost",
               "SERVER_PORT": "80", "SCRIPT_NAME": "/cgi-bin/" + REPORT, "GATEWAY_INTERFACE": "CGI/1.1",
               "CONTENT_TYPE": "application/x-www-form-urlencoded", "CONTENT_LENGTH": str(len(body))}
        return REFERENCE["execute"](self.site, env, str(self.site / "www/cgi-bin" / REPORT), post=body)

    def test_alternate_stale_and_missing_days_leave_caches_and_logs_untouched(self):
        (self.archive / "errors.mon.cache").unlink()
        daily = self.archive / "errors.fri.cache"
        data = read_cache(daily)
        data["TIME_STAMP"] = "expired"
        alpha = data[str(self.cases / "alpha/fri/summary.log")]
        alpha["STATUS"] = [1, 9, 6, 3]
        alpha["archive-only.c"] = alpha.pop("Regression/Reference/C.c")
        daily.write_text("$Cache_data = " + perl_literal(data) + ";\n")
        beta = self.cases / "beta/fri/summary.log"
        os.utime(beta, (self.epoch - 7 * 86400,) * 2)
        before = self.snapshot()
        for extra in ({}, {"import_known_failures": 1}, {"only_known_failures": 1}):
            with self.subTest(extra=extra):
                page = self.report(cache_dir=self.archive, **extra)
                self.assertIn("Read-only report", page)
                self.assertIn("Phase 0 synthetic known", page)
                if not extra:
                    self.assertIn("archive-only.c", page)
                    self.assertIn(" / 6 / 9 ]", page)
                for control in ("update_known_failures.cgi", "update_all_known_failures.cgi", "update_cache.cgi",
                                "import_known_failures=1", 'name="from_schedule"', "Refresh C/S error log"):
                    self.assertNotIn(control, page)
                self.assertEqual(self.snapshot(), before)

    def test_legacy_import_actions_and_explicit_overrides_are_rejected(self):
        before = self.snapshot()
        query = "import_known_failures=1;" + urlencode({"cache_dir": self.archive})
        for response in (self.post(query), self.post(cache_dir=self.archive)):
            self.assertIn("Status: 400", response)
            self.assertIn("read-only", response)
        self.assertEqual(self.snapshot(), before)

    def test_normalized_schedule_cache_keeps_controls_and_clean_import_action(self):
        for extra in ({}, {"cache_dir": str(self.known.parent) + "/./"}):
            with self.subTest(extra=extra):
                page = self.report(**extra)
                self.assertNotIn("Read-only report", page)
                for control in ("update_known_failures.cgi", "update_all_known_failures.cgi", "update_cache.cgi",
                                "import_known_failures=1"):
                    self.assertIn(control, page)
                form = self.report(import_known_failures=1, **extra)
                self.assertIn('name="from_schedule"', form)
                action = form.split('<form method="post" action="', 1)[1].split('"', 1)[0]
                self.assertNotIn("cache_dir", action)
        self.assertIn("Imported 1 annotations", self.post())
        self.assertIn("Imported annotation", self.known.read_text())
