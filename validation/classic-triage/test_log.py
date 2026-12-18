"""Exercise summary links and artifact lookups in a disposable Classic run."""

from html import unescape
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import classic_log_page as page
from lib.classic_triage import load_log


def links(body, page):
    result = {}
    for href, label in re.findall(r'<a href="([^"]+)">([^<]+)</a>', body):
        url = urlsplit(unescape(href))
        if url.path == page:
            fields = parse_qsl(url.query, keep_blank_values=True)
            if len(fields) != len(dict(fields)):
                raise AssertionError(f"Repeated query field in {href}")
            result[unescape(label)] = dict(fields)
    return result


class LogPageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "runs"
        work = self.root / "work+1"
        self.unit = work / "unit"
        self.unit.mkdir(parents=True)
        self.path = self.root / "summary+1.log"
        self.options = self.root / "a+b & c.opt"
        self.path.write_text(f"""# TEST_WORK_DIR --> {work}
# OPTIONS_FILE--> {self.options}
# VIEW        --> alpha+beta
# http://example.invalid/?a=1&b=2
# END OF HEADER
# <script>ignored</script>
# Total Number of PASSES = 1
unit/pass.c
# Total Number of COMPILATION FAILURES = 2
unit/a+b.c
unit/second.c
# Total Number of OUTPUT DIFFERENCE FAILURES = 1
unit/diff.c
""")
        (work / "TMEnv").write_text('export EXT_TO_FE="c:C"\n')
        (self.unit / "a+b.err").write_text('first\nError: "<reason>"\nlast\n')
        (self.unit / "a+b.c.file").write_text("0:<source>:SrcFilechange\n")
        (self.unit / "second.err").write_text("Error: second\n")
        (self.unit / "diff.out.diff").write_text("1c1\n< actual\n---\n> expected\n")
        (self.unit / "diff.file").write_text("3:diff.out.master:MasterFilechange\n")
        self.output = Path(str(self.path) + ".tmout")
        with patch.dict(os.environ, CTI_LEGACY_ARTIFACT_ROOTS=str(self.root)):
            self.log = load_log(str(self.path))

    def test_navigation_including_plus_and_escaped_header(self):
        self.output.write_text("done")
        body = page.render(self.log, {})
        name = str(self.path)
        self.assertEqual(links(body, "get-log-file.cgi"), {"Details": {"log": name, "details": "20"}})
        self.assertEqual(links(body, "rerun_test.cgi"), {"Rerun": {"log": name}})
        self.assertEqual(links(body, "remaster-test.cgi"), {"Remaster": {"log": name}})
        self.assertEqual(links(body, "get-file.cgi"), {"TM output": {"file": str(self.output)}})
        self.assertEqual(links(body, "get-options-file.cgi")[str(self.options)],
                         {"file": str(self.options), "view": "alpha+beta"})
        self.assertIn(self.unit.parent.as_uri(), body)
        self.assertIn('href="http://example.invalid/?a=1&amp;b=2"', body)
        self.assertIn("&lt;script&gt;ignored&lt;/script&gt;", body)
        cases = links(body, "chk_test_errors.cgi")
        self.assertIn("unit/pass.c", cases)
        self.assertEqual(cases["unit/a+b.c"], {"arg": "unit/a+b.c", "details": "1000", "log": name})

    def test_diagnostics_change_notes_and_lookup_toggle(self):
        body = page.render(self.log, {})
        self.assertIn('title="Error: &quot;&lt;reason&gt;&quot;"', body)
        self.assertIn('title="&lt; actual', body)
        self.assertIn("File &lt;source&gt; was updated today", body)
        self.assertIn("File diff.out.master was updated 3 days ago", body)
        self.assertNotIn("TM output", body)
        with patch.object(page, "diagnostic", side_effect=AssertionError("Unexpected diagnostic lookup")):
            concise = page.render(self.log, {"lookup": "0"})
        self.assertNotIn("was updated", concise)
        self.assertNotIn("<acronym", concise)
        self.assertEqual(links(concise, "get-log-file.cgi")["Details"]["lookup"], "0")

    def test_show_counts_header_and_resets_for_each_group(self):
        self.assertEqual(page.show_limit({}), 300)
        body = page.render(self.log, {"details": "2", "show": "3"})
        self.assertIn("file truncated", body)
        self.assertNotIn("Error: second", body)
        self.assertIn("unit/second.c", links(body, "chk_test_errors.cgi"))
        self.assertIn("File diff.out.master was updated", body)
        toggles = links(body, "get-log-file.cgi")
        self.assertEqual(toggles["Concise"], {"log": str(self.path), "show": "3"})
        self.assertEqual(toggles["details=all"], {"log": str(self.path), "details": "all", "show": "3"})
        self.assertEqual(toggles["show=all"], {"log": str(self.path), "details": "2", "show": "all"})
        expanded = page.render(self.log, {"details": "all", "show": "all"})
        self.assertNotIn("file truncated", expanded)
        self.assertIn("Error: second", expanded)
        self.assertIn("first\nError: &quot;&lt;reason&gt;&quot;\nlast", expanded)

    def test_unsafe_or_malformed_optional_artifacts_are_ignored(self):
        outside = self.root.parent / "private"
        outside.write_text("0:private:Error: private")
        self.output.symlink_to(outside)
        marker = self.unit / "a+b.c.file"
        marker.unlink()
        marker.symlink_to(outside)
        (self.unit / "diff.file").write_text("invalid:private")
        error = self.unit / "second.err"
        error.unlink()
        os.link(outside, error)
        body = page.render(self.log, {})
        self.assertNotIn("TM output", body)
        self.assertNotIn("was updated", body)
        self.assertNotIn("Error: private", body)
        self.assertIn("unit/second.c", links(body, "chk_test_errors.cgi"))

    def test_preview_limit_preserves_remaining_case_links(self):
        with patch.object(page, "MAX_BYTES", 4096), patch("lib.classic_case_page.inline_details",
                                                          return_value="X" * 4097) as preview:
            body = page.render(self.log, {"details": "20"})
        preview.assert_called_once()
        self.assertIn("Inline preview limit reached", body)
        self.assertEqual(links(body, "chk_test_errors.cgi").keys(), self.log.cases.keys())

    def test_large_display_falls_back_to_the_plain_log(self):
        with patch.object(page, "MAX_BYTES", 128):
            body = page.render(self.log, {})
        self.assertIn("Display limit reached", body)
        self.assertEqual(links(body, "get-file.cgi")["Open the log"], {"file": str(self.path)})

    def test_unsafe_work_directory_and_case_paths_cannot_supply_notes(self):
        self.log.cases["../ignored.c"] = "COMPILATION FAILURES"
        (self.root / "ignored.err").write_text("Error: private")
        self.assertEqual(page.diagnostic(self.log, "../ignored.c"), "")
        for work in ("", "work", str(self.root.parent), str(self.root / "..")):
            with self.subTest(work=work):
                self.log.header["TEST_WORK_DIR"] = work
                body = page.render(self.log, {})
                self.assertNotIn('href="file:', body)
                self.assertNotIn("<acronym", body)

    def test_bad_limits_rejected(self):
        for params in ({"details": "-1"}, {"details": "1001"}, {"lookup": "2"}, {"show": "some"}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                page.render(self.log, params)


if __name__ == "__main__":
    unittest.main()
