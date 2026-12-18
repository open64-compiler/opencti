"""Exercise Classic per-case views on a disposable summary and artifact tree."""

from html.parser import HTMLParser
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cti.classic_details import PREVIEW_LIMIT
from lib.classic_case_page import inline_details, render
from lib.classic_triage import load_log
from lib.cti_artifact_cgi import MAX_BYTES


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.anchors = {}
        self.panels = set()
        self.artifacts = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input":
            self.fields[attrs["name"]] = attrs.get("value")
        if tag == "details":
            self.panels.add(attrs["id"])
        if tag == "a":
            url = urlsplit(attrs["href"])
            if url.fragment:
                self.anchors[unquote(url.fragment)] = attrs["data-cti-session"]
            if url.path == "get-file.cgi":
                self.artifacts.append(Path(parse_qs(url.query)["file"][0]))


class CasePage(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.work = self.root / "work"
        self.unit = self.work / "Regression/Unit"
        self.unit.mkdir(parents=True)
        self.sources = self.root / "source + files"
        self.sources.mkdir()
        self.test = "Regression/Unit/test+.c"
        self.summary = self.work / "summary+.log"
        self.summary.write_text(
            f"# TEST_WORK_DIR --> {self.work}\n# OPTIONS_FILE --> {self.sources}/options\n"
            f"# CTI_GROUPS --> {self.sources}\n# VIEW --> v<&>\n# REPOSITORY_TYPE --> SVN\n"
            f"# END OF HEADER\n# Total Number of OUTPUT DIFFERENCE FAILURES = 1\n{self.test}\n")
        (self.work / "TMEnv").write_text('export EXT_TO_FE="c:cc f:ftn"\n')
        roots = os.pathsep.join(map(str, [self.work, self.sources]))
        with patch.dict(os.environ, CTI_LEGACY_ARTIFACT_ROOTS=roots):
            self.log = load_log(str(self.summary))

    def page(self, **params):
        return render(self.log, {"arg": self.test, **params})

    def test_links_fields_and_source_previews(self):
        (self.unit / "test+.env").write_text('export ERROR_MASTER_SUFFIX="diag"\nexport OUTPUT_MASTER_SUFFIX="trace"\n')
        (self.unit / "test+.diag").write_text("<script>example</script>")
        (self.unit / "test+.trace").write_text("actual")
        (self.unit / "test+.trace.diff").write_text("comparison")
        (self.unit / "test+.diag.diff").write_text("diagnostic")
        (self.unit / "test+.compile.sh").write_text("# hostinfo: worker1\n")
        (self.unit / "test+.iter_1.compile.sh").write_text("# hostinfo: ignored\n")
        (self.sources / "test+.c").write_text("int value;")
        (self.sources / "expected").write_text("expected output")
        (self.unit / "test+.c").symlink_to(os.path.relpath(self.sources / "test+.c", self.unit))
        (self.unit / "test+.trace.master").symlink_to(self.sources / "expected")
        (self.unit / "test+.diag.master").symlink_to(self.sources / "missing")
        html = self.page()
        page = Page(html)
        self.assertEqual(set(page.anchors), page.panels)
        self.assertEqual(set(page.anchors.values()), {"details"})
        self.assertEqual(page.panels, {p.name for p in self.unit.iterdir()})
        self.assertIn(self.sources / "expected", page.artifacts)
        self.assertIn(self.sources / "test+.c", page.artifacts)
        self.assertIn("int value;", html)
        self.assertIn("expected output", html)
        self.assertIn("&lt;script&gt;example&lt;/script&gt;", html)
        self.assertIn("Host:     worker1", html)
        self.assertIn("No core dumped.", html)
        expected = dict(test=self.test, log=str(self.summary), revision=self.log.revision, scm="SVN",
                        view="v<&>", work_dir=str(self.unit), cti_groups=str(self.sources),
                        master_dir=str(self.sources) + "/")
        self.assertEqual({name: page.fields[name] for name in expected}, expected)
        self.assertIn("No such file or directory.", html)
        self.assertIn("master_err", page.fields)
        self.assertNotIn("master_out", page.fields)
        for kind in ("out", "err"):
            self.assertIn("remaster_" + kind, page.fields)
            self.assertIn("alt_master_" + kind, page.fields)
            self.assertEqual(page.fields["path_alt_master_" + kind], expected["master_dir"])

    def test_application_directory_and_core_archives(self):
        app = self.work / self.test
        app.mkdir()
        (app / "test+.iter_1.compile.sh").write_text("# hostinfo: worker2\n")
        (app / "compare.results").write_text("comparison failed")
        expected = {"nested/core", "core.test+", "test+.core", ".test+.run.aB3456/cores/core.93"}
        ignored = {".test+.run.aB3456/previous/core", ".test+.run.aB3456/cores/core.err",
                   ".other.run.x12345/cores/core", "core.777"}
        for filename in expected | ignored:
            path = app / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (app / ".test+.run.aB3456/cores/core.94").symlink_to(app / "test+.core")
        html = self.page()
        self.assertIn("Host:     worker2", html)
        self.assertIn("comparison failed", html)
        listing, = (line for line in html.splitlines() if line.startswith("Core files: "))
        self.assertEqual(listing, "Core files: " + " ".join(sorted(expected)))

    def test_preview_limits_and_inline_details(self):
        (self.unit / "test+.out").write_text("first\nsecond\nsecret middle\nthird\nlast\n")
        (self.unit / "test+.remote_run").write_bytes(b"\x00binary content")
        with (self.unit / "test+.log").open("wb") as stream:
            stream.truncate(MAX_BYTES + 1)
        for html in [self.page(details="4"), inline_details(self.log, self.test, 4)]:
            self.assertIn("first\nsecond", html)
            self.assertIn("third\nlast", html)
            self.assertIn("file truncated", html)
            self.assertNotIn("secret middle", html)
            self.assertNotIn("binary content", html)
            self.assertIn("viewer limit", html)
        self.assertIn("secret middle", self.page(details="all"))
        self.assertNotIn("<input", inline_details(self.log, self.test, 4))
        self.assertIn('<details id="test+.out">', self.page(**{"test+.out": "1"}))
        with self.assertRaises(ValueError):
            self.page(details="-1")

    def test_large_previews_keep_both_ends_and_link_to_the_artifact(self):
        path = self.unit / "test+.trace.log"
        path.write_text("start\n" + ("x" * PREVIEW_LIMIT) + "\nend\n")
        html = self.page(details="all")
        self.assertIn("start\n", html)
        self.assertIn("\nend\n", html)
        self.assertIn("file truncated", html)
        self.assertEqual(Page(html).artifacts, [path])
        # Count only payload bytes. A random temporary path can also contain x.
        payload = html.split("start\n", 1)[1].split("\nend\n", 1)[0]
        self.assertEqual(payload.count("x"), PREVIEW_LIMIT - len("start\n\nend\n"))
        (self.unit / "test+.z.log").write_text("over the inline budget")
        inline = inline_details(self.log, self.test, 0)
        self.assertIn("preview limit reached", inline)
        self.assertNotIn("over the inline budget", inline)

    def test_disallowed_paths_and_undeclared_cases(self):
        secret = self.root / "private"
        secret.write_text("not public")
        (self.unit / "test+.out.master").symlink_to(secret)
        (self.unit / "test+.compile.sh").symlink_to(secret)
        os.link(secret, self.unit / "test+.log")
        html = self.page()
        self.assertNotIn(str(secret), html)
        self.assertNotIn("not public", html)
        self.assertNotIn("not public", inline_details(self.log, self.test, 2))
        self.assertFalse(Page(html).artifacts)
        self.assertEqual(Page(html).fields["master_dir"], "")
        with self.assertRaises(ValueError):
            self.page(arg="Regression/Unit/other.c")
        self.log.cases["../private"] = "FAILURES"
        with self.assertRaises(ValueError):
            self.page(arg="../private")
        self.log.header["TEST_WORK_DIR"] = str(self.root)
        with self.assertRaises(PermissionError):
            self.page()


if __name__ == "__main__":
    unittest.main()
