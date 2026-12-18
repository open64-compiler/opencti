"""Exercise the real Classic GET and POST contracts using copied schedules and logs."""
from html import unescape
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode

from lib.classic_data import perl_literal, read_cache
from lib.classic_known_failures import bucket_index

ROOT = Path(__file__).resolve().parents[2]
CHECK = runpy.run_path(str(Path(__file__).with_name("check.py")))
REF, ANNOTATIONS = CHECK["REF"], CHECK["ANNOTATIONS"]
EDIT, BULK = CHECK["EDIT"], CHECK["BULK"]
B, C = CHECK["PREFIX"] + "B.c", CHECK["PREFIX"] + "C.c"


def write_cache(path, value):
    path.write_text("$Cache_data = " + perl_literal(value) + ";\n", encoding="latin-1")


class EditorSafety(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="cti-editor-")
        self.addCleanup(folder.cleanup)
        epoch = json.loads((REF["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
        self.site, self.env, self.cases, self.target, self.source, self.cache = ANNOTATIONS["deployment"](
            Path(folder.name).resolve(), epoch)
        self.env.update(PYTHONPATH=str(ROOT), CTI_LEGACY_ARTIFACT_ROOTS=str(self.cases))
        for name in CHECK["CGI"]:
            shutil.copy2(ROOT / name, self.site / name)
        self.alpha = self.cases / "alpha/fri/summary.log"
        self.beta = self.cases / "beta/fri/summary.log"
        self.options = {"opt": self.cases / "reference.opt", "view": "alpha", "day": "fri",
                        "cache_dir": self.cache.parent, "log": self.alpha, "sched": self.target}
        self.bulk = {"day": "fri", "file": self.cache, "sched": self.target}

    def get(self, page=EDIT, params=None):
        if params is None:
            params = self.options if page == EDIT else self.bulk
        return REF["request"](self.site, self.env, page, params)

    def fields(self, *args):
        return REF["EditorFields"](self.get(*args)).hidden

    def submit(self, fields, page=EDIT, *, legacy=False, status=302):
        if legacy:
            kind = "multipart/form-data; boundary=CTI"
            body = "".join(f'--CTI\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                           for k, v in fields.items()) + "--CTI--\r\n"
            data = body.encode("latin-1")
        else:
            kind = "application/x-www-form-urlencoded"
            data = urlencode(fields, doseq=True).encode("ascii")
        env = {**self.env, "REQUEST_METHOD": "POST", "CONTENT_TYPE": kind, "CONTENT_LENGTH": str(len(data))}
        result = subprocess.run([ROOT / "www/cgi-bin" / page], input=data, env=env, cwd=self.site,
                                check=True, capture_output=True, timeout=20)
        response = result.stdout.decode("utf-8")
        self.assertTrue(response.startswith(f"Status: {status} "), response)
        return response

    def test_one_bucket_control_for_two_days_and_exact_bulk_delete(self):
        wed = self.cases / "alpha/wed/summary.log"
        day = {**self.bulk, "day": "wed"}
        self.submit({**self.fields(BULK, day), "add": "Add", "day_failures": f"{wed},{B}",
                     "comments": "Wednesday only"}, BULK)
        html = self.get()
        form = REF["EditorFields"](html)
        self.assertEqual(form.fields.count("ck_delete_" + B), 1)
        self.assertIn("for all days", html)
        self.assertIn("Wednesday only", html)
        self.assertIn("Phase 0 synthetic", html)
        saved = self.cache.read_bytes()
        self.submit({**self.fields(BULK), "delete": "Delete", "known_failures": f"{wed},{B}"}, BULK)
        self.assertIn(B, read_cache(self.cache)[str(self.alpha)])
        self.assertNotIn(str(wed), read_cache(self.cache))
        self.cache.write_bytes(saved)
        self.submit({**form.hidden, "delete": "Delete", "ck_delete_" + B: "on"})
        self.assertEqual(list(read_cache(self.cache)), [str(self.beta)])

    def test_stale_comment_delete_and_stale_bulk_form(self):
        bucket, bulk = self.fields(), self.fields(BULK)
        self.submit({**bulk, "add": "Add", "day_failures": f"{self.alpha},{B}", "comments": "Changed"}, BULK)
        before = self.cache.read_bytes()
        self.submit({**bucket, "delete": "Delete", "ck_delete_" + B: "on",
                     "delete_opt": "rd_delete_alike_com"}, status=409)
        self.submit({**bulk, "delete": "Delete", "known_failures": f"{self.alpha},{B}"}, BULK, status=409)
        self.assertEqual(self.cache.read_bytes(), before)

    def test_stale_failure_after_refresh_and_missing_revision(self):
        before = self.cache.read_bytes()
        fields = {**self.fields(), "add": "Add", "comm_" + C: "Old execution failure"}
        self.alpha.write_text(self.alpha.read_text().replace("EXECUTION FAILURES", "COMPILATION FAILURES"))
        daily = self.cache.parent / "errors.fri.cache"
        data = read_cache(daily)
        data[str(self.alpha)][C] = {"ERR_TYPE": "COMPILATION FAILURES", "ERR_MSG": "New compiler error"}
        write_cache(daily, data)
        self.submit(fields, status=409)
        del fields["revision"]
        self.submit(fields, status=409)
        self.assertEqual(self.cache.read_bytes(), before)
        self.submit({**self.fields(), "add": "Add", "comm_" + C: "New classification"})
        self.assertEqual(read_cache(self.cache)[str(self.alpha)][C]["ERR_TYPE"], "COMPILATION FAILURES")

    def test_same_verdict_replaced_summary_and_changed_diagnostic(self):
        saved = self.cache.read_bytes()
        fields = self.fields()
        with self.alpha.open("a") as stream:
            stream.write("# a new run\n")
        self.submit({**fields, "add": "Add", "comm_" + C: "Stale"}, status=409)
        fields = self.fields()
        daily = self.cache.parent / "errors.fri.cache"
        data = read_cache(daily)
        data[str(self.alpha)][B]["ERR_MSG"] = "Updated diagnostic"
        write_cache(daily, data)
        self.submit({**fields, "add": "Add", "comm_" + B: "Stale"}, status=409)
        self.assertEqual(self.cache.read_bytes(), saved)

    def test_large_selected_and_unavailable_unrelated_summary(self):
        with self.alpha.open("ab") as stream:
            stream.write((b"#" * 1023 + b"\n") * 8192)
        self.beta.chmod(0)
        self.submit({**self.fields(), "add": "Add", "comm_" + C: "Large log"})
        self.assertEqual(read_cache(self.cache)[str(self.alpha)][C]["ERR_COMM"], "Large log")

    def test_legacy_plus_and_latin1_multipart(self):
        self.target.write_text(self.target.read_text().replace("reference.opt", "C++.opt"))
        for page in ("show-failures.cgi", EDIT):
            name = "www/cgi-bin/" + page
            (self.site / name).write_bytes(subprocess.check_output(
                ["git", "show", f"{CHECK['BASE']}:{name}"], cwd=ROOT))
        old = self.get("show-failures.cgi", {"sched": self.target, "old_log": "OK"})
        params = next(row for row in CHECK["Details"](old).editors if row.get("log") == str(self.alpha))
        fields = self.fields(EDIT, params)
        self.assertEqual(Path(fields["opt"]).name, "C  .opt")
        response = self.submit({**fields, "add": "Add", "comm_" + C: "café"}, legacy=True)
        self.assertIn("C%2B%2B.opt", response)
        self.assertEqual(read_cache(self.cache)[str(self.alpha)][C]["ERR_COMM"], "café")

    def test_legacy_names_prefer_exact_and_refuse_ambiguous(self):
        rows = [{"options": name, "view": "alpha"} for name in ("C++.opt", "C +.opt", "C  .opt")]
        fields = {"opt": "C  .opt", "view": "alpha"}
        self.assertEqual(bucket_index(rows, fields, None, None, True), 2)
        with self.assertRaises(ValueError):
            bucket_index(rows[:2], fields, None, None, True)

    def test_unversioned_multipart_cannot_replace_or_remove_existing_notes(self):
        before = self.cache.read_bytes()
        for action in ({"delete": "Delete", "ck_delete_" + B: "on"},
                       {"add": "Add", "comm_" + B: "Overwrite"},
                       {"add": "Add", "comm_" + C: "Expand", "add_opt": "rd_add_alike"}):
            self.submit({**self.options, **action}, legacy=True, status=409)
            self.assertEqual(self.cache.read_bytes(), before)

    def test_unicode_literal_round_trip_in_both_readers_and_report(self):
        comment = 'café — 缺陷 🔧 "$value" @tag <x> & \\x{41}'
        self.submit({**self.fields(), "add": "Add", "comm_" + C: comment})
        self.assertEqual(read_cache(self.cache)[str(self.alpha)][C]["ERR_COMM"], comment)
        old = ANNOTATIONS["read_classic"](self.site, self.env, self.cache, self.cases)
        self.assertEqual(next(row[-2] for row in old if row[1] == C), comment)
        self.assertIn(comment, unescape(self.get()))
        report = self.get("show-failures.cgi", {"sched": self.target, "old_log": "OK", "known_failures": 1})
        self.assertIn(comment, unescape(report))
        self.assertNotIn("<x>", report)

    def test_invalid_records_abort_before_replacing_destination(self):
        source = self.cases / "source-cache" / self.cache.name
        good = read_cache(source)
        log = next(iter(good))
        backup = self.cache.with_name(self.cache.name + ".bak1")
        backup.write_bytes(b"protected backup")
        before = self.cache.read_bytes()
        for bad in ({log: {"site-data": {}}}, {log: {B: {"ERR_TYPE": "  "}}}, {"invalid": []},
                    {log: {B: "bad"}}, {**good, "unmatched": {C: {"ERR_TYPE": "FAIL", "ERR_MSG": []}}},
                    {**good, "unmatched": {C: {"ERR_TYPE": "FAIL", "ERR_COMM": {}}}}):
            with self.subTest(source=bad):
                write_cache(source, bad)
                result = subprocess.run([ROOT / "bin/www/import_known_failures.py", "-from", self.source,
                                         "-to", self.target], capture_output=True, env=self.env, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"Import failed", result.stderr)
                self.assertEqual(self.cache.read_bytes(), before)
                self.assertEqual(backup.read_bytes(), b"protected backup")
                self.assertFalse(Path(str(self.cache) + ".bak2").exists())
