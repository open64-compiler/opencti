"""Follow a copied CGI redirect into the failure and annotation APIs on large logs."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from readers import CASE, ORIGIN, REFERENCE, ROOT, TERMINAL, TOOLS
from cti.api import APIError
from cti.classic_annotations import ClassicAnnotations
from cti.classic_details import ClassicDetails
from cti.classic_failures import ClassicFailures
from cti.classic_files import ClassicFiles
from cti.classic_navigation import export
from cti.classic_refresh import ClassicRefresh
from cti.classic_schedules import ClassicSchedules, hashed_lines
from cti.store import Store
from lib.classic_navigation import verified_cases
from lib.cti_artifacts import MAX_BYTES


class TerminalLinks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="classic-terminal-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.site = root / "site"
        self.epoch = json.loads((TOOLS["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
        env = {"PATH": os.environ["PATH"], "CTI_HOME": str(self.site), "DTM_HOME": "", "TZ": "UTC",
               "FIXTURE_EPOCH": str(self.epoch), "CT": "/usr/bin/true", "CAT": "/bin/cat", "CTI_SHELL": "/bin/sh",
               "REPOSITORY_TYPE": "SVN", "PYTHONDONTWRITEBYTECODE": "1"}
        schedule, self.seed, self.log, *_ = REFERENCE["fixture"](root, env, self.epoch)
        self.content = self.log.read_bytes()
        self.sched = json.loads(schedule.read_text())["schedule"]
        self.catalog = root / "links.json"
        self.publish(self.content)
        schedules = ClassicSchedules([f"demo={schedule}"], ROOT, ORIGIN)
        self.failures = ClassicFailures([f"demo={self.seed}"], self.catalog, schedules, ROOT, ORIGIN)
        self.files = ClassicFiles([str(root / "cases")], schedules, self.failures)
        self.failures.files = self.files
        state = Store.create(root / "state").root
        self.editor = ClassicAnnotations(self.failures, state)
        ClassicRefresh(self.failures, ["demo"], state)
        index = root / "navigation.json"
        index.write_text(json.dumps(export("http://127.0.0.1:8888", "demo", self.files,
                                           ClassicDetails([], self.failures, ROOT))))
        self.env = {**env, "OPENCTI_NAVIGATION_FILE": str(index)}

    def publish(self, raw):
        self.catalog.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [{
            "id": REFERENCE["CAPTURE"], "log": str(self.log), "test": CASE, "dashboard_url": ORIGIN,
            "log_sha256": sha256(raw).hexdigest()}]}))

    def install(self, raw):
        self.log.write_bytes(raw)
        os.utime(self.log, (self.epoch, self.epoch))
        self.publish(raw)
        self.seed.write_text(TOOLS["execute"](self.site, self.env, str(self.site / "tools/export-classic-schedule"),
                                               "--editable-failures", self.sched))
        self.assertEqual(json.loads(self.seed.read_bytes())["buckets"][0]["cells"]["fri"]["sha256"],
                         sha256(raw).hexdigest())

    def follow(self):
        params = urlencode({"sched": self.sched, "old_log": "OK", "bucketin": "alpha", "known_failures": 1})
        env = dict(self.env, REQUEST_METHOD="GET", QUERY_STRING=params, SERVER_NAME="localhost", SERVER_PORT="80",
                   SCRIPT_NAME="/cgi-bin/show-failures.cgi", GATEWAY_INTERFACE="CGI/1.1")
        result = TOOLS["execute"](self.site, env, str(self.site / "www/cgi-bin/show-failures.cgi"))
        self.assertTrue(result.startswith("Status: 303"), result[:200])
        link = urlsplit(next(line[10:] for line in result.splitlines() if line.startswith("Location: ")))
        self.assertEqual(link.path, "/classic-failures")
        options = parse_qs(link.query)
        name, = options.pop("schedule")
        report = self.failures.resolve(f"/v1/classic-failures/{name}", urlencode(options, doseq=True))
        with patch("cti.classic_failures.time", return_value=self.epoch):
            view = report.read()
        friday = next(i for i, col in enumerate(view["columns"]) if col["day"] == "fri")
        cell = view["rows"][0]["cells"][friday]
        return cell, next(item for item in cell["failures"] if item["test"] == CASE)

    def test_verified_terminal_and_editor_across_viewer_limit(self):
        for size, late in ((MAX_BYTES, True), (MAX_BYTES + 1, False), (MAX_BYTES + len(self.content) + 2, True)):
            with self.subTest(size=size, late=late):
                padding = b"#" + b"x" * (size - len(self.content) - 2) + b"\n"
                raw = padding + self.content if late else self.content + padding
                self.install(raw)
                cell, row = self.follow()
                self.assertEqual((cell["status"], cell["stale"], row["terminal"]), ("failed", False, TERMINAL))
                self.assertEqual(verified_cases(self.log, {CASE}), (sha256(raw).hexdigest(), {CASE}))
                scope = parse_qs(urlsplit(cell["update"]).query)
                name, = scope.pop("schedule")
                scope.pop("report")
                path = f"/v1/classic-annotations/{name}"
                query = urlencode(scope, doseq=True)
                editor = self.editor.resolve(path, query).read()
                item = next(entry for entry in editor["daily"] if entry["test"] == CASE)
                self.assertTrue(item["verified"])
                self.assertEqual(item["terminal"], TERMINAL)
                action = {"operation": "add", "mode": "selected", "comments": {item["id"]: "triage"}, "pattern": ""}
                self.assertTrue(self.editor.resolve(path + "/preview", query).write(action)["changes"])
                if size > MAX_BYTES:
                    key, = parse_qs(urlsplit(cell["log"]).query)["file"]
                    with self.assertRaises(APIError) as error:
                        self.files.resolve(f"/v1/classic-files/{name}/{key}", "").read()
                    self.assertEqual(error.exception.status, 413)
                self.assertEqual(self.log.read_bytes(), raw)

    def denied(self):
        cell, row = self.follow()
        self.assertTrue(cell["stale"])
        self.assertIsNone(cell["update"])
        self.assertIsNone(row["terminal"])

    def test_no_access_for_mismatched_or_replaced_summary(self):
        prefix = b"#" + b"x" * MAX_BYTES + b"\n"
        raw = prefix + self.content
        self.install(raw)
        self.publish(raw + b"# wrong catalog\n")
        self.assertIsNone(self.follow()[1]["terminal"])
        self.publish(raw)
        self.log.write_bytes(raw + b"# changed after viewer limit\n")
        self.denied()
        # A matching digest alone cannot resurrect a case with another verdict.
        for kind in (b"PASSES", b"EXECUTION FAILURES"):
            self.install(raw.replace(b"COMPILATION FAILURES", kind))
            self.denied()
        self.install(raw)
        saved = self.log.with_suffix(".saved")
        self.log.rename(saved)
        self.log.symlink_to(saved)
        self.denied()
        self.log.unlink()
        os.link(saved, self.log)
        self.denied()
        self.log.unlink()
        self.log.write_bytes(raw)

        def replace_during_scan(stream, size, digest):
            yield from hashed_lines(stream, size, digest)
            # Even a byte-identical replacement must force a fresh verification.
            if saved.exists() and os.path.samestat(os.fstat(stream.fileno()), self.log.stat()):
                saved.replace(self.log)

        with patch("cti.classic_schedules.hashed_lines", replace_during_scan):
            self.denied()
        self.assertFalse(saved.exists())
        self.assertEqual(self.follow()[1]["terminal"], TERMINAL)


if __name__ == "__main__":
    unittest.main()
