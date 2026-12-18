"""Check Classic GET actions with disposable logs, controls and diagnostics."""
from html.parser import HTMLParser
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lib.classic_action_forms import render
from lib.classic_triage import load_log


class Form(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.buttons = []
        self.selected = []
        self.groups = []
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.method = attrs["method"]
        elif tag == "a":
            url = urlsplit(attrs["href"])
            self.links.append((url.path, parse_qs(url.query)))
        elif tag == "input":
            name = attrs.get("name")
            if name == "submit":
                self.buttons.append(attrs["value"])
            elif name:
                self.fields[name] = attrs.get("value", "")
                if "checked" in attrs:
                    self.selected.append(name)
            elif attrs.get("type") == "checkbox":
                self.groups.append(attrs.get("data-group"))


class ActionForms(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.unit = self.root / "work/Regression/Unit"
        self.unit.mkdir(parents=True)
        self.path = self.root / "summary + test.log"
        self.path.write_text(
            f"# TEST_WORK_DIR --> {self.root}/work\n# OPTIONS_FILE--> /configs/a+b.opt\n"
            '# CTI_GROUPS --> /groups\n# REPOSITORY_TYPE --> SVN\n# VIEW --> test<&>\n'
            "# DTM_POOL --> p:h1,h2/extra#tail\n# SEND_LOG --> original@example.test\n"
            "# http://localhost/get-log-file.cgi?log=test\n# END OF HEADER\n"
            "# TOTAL TESTS=3, PASS=1, FAIL=2\n# Total Number of PASSES = 1\nRegression/Unit/ok.c\n"
            "# Total Number of COMPILATION FAILURES = 2\nRegression/Unit/a&+.c\nRegression/Unit/b.c\n"
            "unlisted.c\n")
        env = patch.dict(os.environ, CTI_HOME=str(ROOT), CTI_LEGACY_ARTIFACT_ROOTS=str(self.root),
                         HTTP_COOKIE="dtm_pool_ck=old; send_log_ck=case%2Btriage%40example.test")
        env.start()
        self.addCleanup(env.stop)
        self.log = load_log(str(self.path))

    def test_rerun_fields_and_navigation(self):
        page = Form(render(self.log, "rerun", {"ALL": "1", "dir": "forged", "scm": "other"}))
        self.assertEqual(page.method, "post")
        self.assertEqual(page.buttons, ["Start rerun", "Preview it !"])
        self.assertEqual(page.groups, [None, "1", "2"])
        self.assertEqual(page.selected, ["ck_CF_Regression/Unit/a&+.c", "ck_CF_Regression/Unit/b.c"])
        expected = dict(log=str(self.path), revision=self.log.revision, dir=str(self.root / "work"),
                        cti_groups="/groups", scm="SVN", view="test<&>", run_view="test<&>",
                        dtm_pool="p:h1,h2", send_log="case+triage@example.test")
        self.assertEqual(page.fields, {**expected, **dict.fromkeys(page.selected, ""), "ck_PAS_Regression/Unit/ok.c": ""})
        self.assertIn(("get-options-file.cgi", {"file": ["/configs/a+b.opt"], "view": ["test<&>"]}), page.links)
        self.assertIn(("chk_test_errors.cgi", {"log": [str(self.path)], "details": ["1000"],
                                               "arg": ["Regression/Unit/a&+.c"]}), page.links)

    def test_all_failures_preserves_explicit_selection(self):
        passed = "ck_PAS_Regression/Unit/ok.c"
        first = "ck_CF_Regression/Unit/a&+.c"
        second = "ck_CF_Regression/Unit/b.c"
        for action in ("rerun", "remaster"):
            with self.subTest(action=action):
                self.assertEqual(Form(render(self.log, action, {"ALL": "1"})).selected, [first, second])
                page = Form(render(self.log, action, {"ALL": "1", passed: "", first: "off"}))
                self.assertEqual(page.selected, [passed, second])

    def test_wrkroot_and_per_case_selection(self):
        self.path.write_text(self.log.text.replace("# VIEW --> test<&>", "# WRKROOT --> /tmp/work"))
        page = Form(render(load_log(str(self.path)), "rerun", {"ALL": "0", "ck_CF_Regression/Unit/b.c": ""}))
        self.assertEqual(page.selected, ["ck_CF_Regression/Unit/b.c"])
        self.assertNotIn("run_view", page.fields)
        self.assertEqual(page.fields["run_wrkroot"], "/tmp/work")

    def test_manual_remaster_and_comment(self):
        manual = Form(render(None, "remaster", {}))
        self.assertEqual(manual.fields, {"log": ""})
        self.assertEqual(manual.buttons, ["Get log file"])
        page = Form(render(self.log, "remaster", {"userid": "operator", "comment": 'review "a"'}))
        self.assertEqual(page.buttons, ["Start remaster", "Preview it !"])
        self.assertEqual(page.fields["userid"], "operator")
        self.assertEqual(page.fields["comment"], 'review "a"')
        self.assertEqual(page.fields["send_log"], "case+triage@example.test")
        self.assertFalse(page.selected)
        self.assertNotIn("run_view", page.fields)
        self.assertNotIn("dtm_pool", page.fields)
        self.path.write_text("# Total Number of SITE ERRORS = 1\ncase.c\n")
        minimal = Form(render(load_log(str(self.path)), "remaster", {}))
        self.assertTrue({"userid", "comment", "send_log", "ck_UNK_case.c"} <= minimal.fields.keys())

    def test_group_lookup_limit_and_html_escaping(self):
        (self.unit / "a&+.err").write_text('first: error: "<issue>"\n')
        (self.unit / "b.err").write_text("second: error: other\n")
        html = render(self.log, "rerun", {"show": "3", "ALL": "1"})
        self.assertIn("first: error: &quot;&lt;issue&gt;&quot;", html)
        self.assertNotIn("second: error:", html)
        self.assertIn(("", {"show": ["all"], "log": [str(self.path)], "ALL": ["1"]}), Form(html).links)
        self.assertIn("second: error:", render(self.log, "rerun", {"show": "all"}))
        with patch("lib.classic_action_forms.MAX_BYTES", 1), self.assertRaisesRegex(ValueError, "display limit"):
            render(self.log, "rerun", {})

    def test_untrusted_cookie_and_field_values(self):
        for value in ("invalid%0Aheader", "bad%FF", "x" * 81):
            os.environ["HTTP_COOKIE"] = "send_log_ck=" + value
            self.assertEqual(Form(render(self.log, "rerun", {})).fields["send_log"], "")
        os.environ["HTTP_COOKIE"] = "send_log_ck=%22%3E%3Cscript%3E"
        html = render(self.log, "remaster", {"comment": '"><img src=x>'})
        self.assertEqual(html.count("<script>"), 1)  # Only the selection controls.
        self.assertEqual(Form(html).fields["send_log"], '"><script>')
        self.assertNotIn("<img", html)
        self.assertIn("&quot;&gt;&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
