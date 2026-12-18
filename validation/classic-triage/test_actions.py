"""Exercise the four real CGI programs with disposable dTM and SSH recorders."""
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from lib.classic_triage_actions import reserve, rerun_options

CASE = "chk_test_errors.cgi"
LOG = "get-log-file.cgi"
RERUN = "rerun_test.cgi"
REMASTER = "remaster-test.cgi"
TEST = "Regression/Unit/one.c"
CHOICE = "ck_ODF_" + TEST
ORIGIN = "https://classic.example.test"


class Actions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.work = self.base / "work"
        self.unit = self.work / "Regression/Unit"
        self.unit.mkdir(parents=True)
        self.groups = self.base / "groups"
        self.groups.mkdir()
        self.master = self.groups / "one.out"
        self.master.write_text("expected\n")
        (self.unit / "one.out.master").symlink_to(self.master)
        (self.unit / "one.out.diff").write_text("diff\n")
        (self.unit / "one.out").write_text("observed\n")
        (self.work / "TMEnv").write_text('export EXT_TO_FE="c:CC"\n')
        self.log = self.base / "summary+a.log"
        self.log.write_text(f"""# TEST_WORK_DIR --> {self.work}
# CTI_GROUPS --> {self.groups}
# REPOSITORY_TYPE --> SVN
# VIEW --> None
# OPTIONS_FILE--> /fixtures/current.opt
# OPTIONSFILE2--> /fixtures/extra.opt
# DTM_POOL --> alpha
# DISTRIBUTED_TM --> true
# DTM_CPUARCH --> aarch64
# -px "OPT_LEVEL=0"
# -x "TEST_WORK_DIR={self.work}" "LOG={self.log}" "SEND_LOG=old" "TESTS=all" "SELECTIONS=stale" "CC_OPTIONS=-O0 -g"
# END OF HEADER
# Total Number of OUTPUT DIFFERENCE FAILURES = 2
{TEST}
Regression/Unit/two.c
""")
        self.digest = sha256(self.log.read_bytes()).hexdigest()
        policy = self.base / "actions.json"
        policy.write_text(json.dumps({"origin": ORIGIN, "logs": {str(self.log): {
            "sha256": self.digest, "rerun": ["review"], "remaster": ["review"],
            "pools": ["alpha:fixture-host"]}}}))
        config = self.base / "site.xml"
        config.write_text("<dTM><server><host>fixture-server</host><admin>site-admin</admin></server></dTM>")
        self.records = self.base / "calls"
        recorder = self.base / "fixture-ssh"
        recorder.write_text("""#!/usr/bin/env python3
import sys, os, json
with open(os.environ["RECORDS"], "a") as stream:
    print(json.dumps(sys.argv[1:]), file=stream)
print("<transport response>")
sys.exit(int(os.environ.get("EXIT_CODE", "0")))
""")
        recorder.chmod(0o700)
        lookup = self.base / "bin/dtm.py"
        lookup.parent.mkdir()
        lookup.write_text("""#!/usr/bin/env python3
import sys
assert sys.argv[1:] == ["-pool_status", "alpha"]
print("alpha:disabled:aarch64:node:true:false")
print("alpha:wrong-arch:x86:node:true:true")
print("alpha:available:aarch64:node:true:true")
""")
        lookup.chmod(0o700)
        self.env = dict(PATH=os.environ["PATH"], CTI_HOME=str(ROOT), CTI_USER="runner",
                        CTI_LEGACY_ARTIFACT_ROOTS=str(self.base), CTI_CLASSIC_ACTIONS=str(policy),
                        REMOTE_USER="review", HTTP_ORIGIN=ORIGIN, DTM_CONF=str(config),
                        Secure_Shell=str(recorder), RECORDS=str(self.records), DTM_HOME=str(self.base))
        self.fields = {"log": str(self.log), "revision": self.digest, CHOICE: "", "submit": "Start rerun"}
        self.batch = {**self.fields, "userid": "review", "comment": "expected fix", "submit": "Start remaster"}
        self.single = {"log": str(self.log), "revision": self.digest, "test": TEST, "remaster_out": "1"}

    def request(self, page, fields, get=False, **env):
        encoded = urlencode(fields, doseq=True)
        cgi = dict(self.env, REQUEST_METHOD="GET" if get else "POST",
                   QUERY_STRING=encoded if get else "", CONTENT_LENGTH=str(len(encoded)),
                   CONTENT_TYPE="application/x-www-form-urlencoded", **env)
        result = subprocess.run([sys.executable, "-B", ROOT / "www/cgi-bin" / page],
                                cwd=self.base, env=cgi, text=True, input="" if get else encoded,
                                capture_output=True, check=True, timeout=15)
        self.assertFalse(result.stderr, result.stderr)
        return result.stdout

    def calls(self):
        return [json.loads(line) for line in self.records.read_text().splitlines()]

    def test_preview_is_read_only_and_restores_flags_and_selected_cases(self):
        for page, form in ((RERUN, self.fields), (REMASTER, self.batch)):
            output = unescape(self.request(page, {**form, "submit": "Preview it !"}, REMOTE_USER=""))
            self.assertIn("Preview", output)
            if page == RERUN:
                self.assertIn('export Regression_Unit_TESTS="one.c"', output)
                self.assertIn("-px OPT_LEVEL=0 -x 'CC_OPTIONS=-O0 -g'", output)
                self.assertNotIn("SELECTIONS=stale", output)
            else:
                self.assertIn("remaster-test.pl", output)
        self.assertFalse(self.records.exists())
        self.assertFalse(list(self.work.glob("rerun.*")))

    def test_distinct_reruns_and_saved_overrides_cannot_reset_the_original(self):
        for pool in ("alpha", "alpha:fixture-host"):
            output = self.request(RERUN, {**self.fields, "dtm_pool": pool, "dir": "/forged"})
            self.assertIn("Rerun submitted", output)
            self.assertIn("get-log-file.cgi?", output)
        self.assertEqual([call[:3] for call in self.calls()],
                         [["-l", "runner", "available"], ["-l", "runner", "fixture-host"]])
        for *_, command in self.calls():
            args = shlex.split(command)
            self.assertIn("-d", args)
            self.assertIn("-nomail", args)
            self.assertIn("CC_OPTIONS=-O0 -g", args)
            self.assertFalse(any(arg.startswith(("TEST_WORK_DIR=", "LOG=", "SEND_LOG=")) for arg in args))
            self.assertNotIn("/forged", command)
            opt = Path(args[args.index("-f") + 1])
            self.assertEqual(opt.stat().st_mode & 0o777, 0o640)
            self.assertEqual(opt.read_text(), '. /fixtures/current.opt\n. /fixtures/extra.opt\n'
                             'export SELECTIONS="Regression/Unit"\nexport Regression_Unit_TESTS="one.c"\n\n')
            for flag, suffix in (("-w", ".work"), ("-l", ".log")):
                self.assertEqual(args[args.index(flag) + 1], str(opt.with_suffix(suffix)))
        self.assertEqual(len(list(self.work.glob("rerun.*.opt"))), 2)
        self.assertEqual(sha256(self.log.read_bytes()).hexdigest(), self.digest)

    def test_occupied_rerun_paths_including_dangling_links_are_preserved(self):
        (self.work / "rerun.1.opt").write_text("old options")
        (self.work / "rerun.2.log").symlink_to("missing")
        (self.work / "rerun.3.work").mkdir()
        with patch("lib.classic_triage_actions.secrets.randbits", side_effect=[1, 2, 3, 4]):
            opt, *_ = reserve(self.work, "new options")
        self.assertEqual(opt.name, "rerun.4.opt")
        self.assertEqual((self.work / "rerun.1.opt").read_text(), "old options")
        self.assertTrue((self.work / "rerun.2.log").is_symlink())
        self.assertTrue((self.work / "rerun.3.work").is_dir())

    def test_batch_single_and_alternate_remaster_use_authoritative_fields(self):
        forms = [(REMASTER, {**self.batch, "ck_ODF_Regression/Unit/two.c": ""}),
                 (CASE, self.single), (CASE, {**self.single, "master_err": "1"}),
                 (CASE, {**self.single, "alt_master_out": "1", "path_alt_master_out": "alternate.out"})]
        for page, params in forms:
            if params != self.single:
                params.pop("remaster_out", None)
            response = self.request(page, {**params, "cti_groups": "/forged", "dir": "/forged", "scm": "RCS"})
            self.assertIn("Remaster command completed", response)
            self.assertIn("&lt;transport response&gt;", response)
        calls = self.calls()
        self.assertEqual(len(calls), 4)
        for call, kind in zip(calls, ("err,out", "out", "err", "out")):
            self.assertEqual(call[:3], ["-l", "site-admin", "fixture-server"])
            args = shlex.split(call[3])
            self.assertEqual(args[args.index("-type") + 1], kind)
            self.assertIn(str(self.groups), args)
            self.assertIn(str(self.work), args)
            self.assertIn("SVN", args)
            self.assertNotIn("/forged", args)
        self.assertIn("Regression/Unit/two.c", calls[0][3])
        self.assertIn(str(self.groups / "alternate.out"), calls[-1][3])
        self.assertEqual(self.master.read_text(), "expected\n")

    def test_wrong_user_origin_pool_selection_or_summary_never_launches(self):
        for overrides in ({"REMOTE_USER": "guest"}, {"HTTP_ORIGIN": "https://elsewhere.invalid"},
                          {"CTI_CLASSIC_ACTIONS": ""}):
            self.assertIn("Status: 403", self.request(RERUN, self.fields, **overrides))
        for changes in ({"dtm_pool": "alpha:other"}, {"run_wrkroot": "/another"},
                        {"run_view": "other"}, {"ck_CF_fake": ""}, {"submit": "unknown"},
                        {"log": [str(self.log), str(self.log)]}):
            self.assertIn("Status: 4", self.request(RERUN, {**self.fields, **changes}))
        self.log.write_text(self.log.read_text() + "# changed\n")
        self.assertIn("Status: 409", self.request(REMASTER, self.batch))
        self.assertIn("Status: 403", self.request(REMASTER, {**self.batch,
                      "revision": sha256(self.log.read_bytes()).hexdigest()}))
        self.assertFalse(self.records.exists())
        self.assertFalse(list(self.work.glob("rerun.*")))

    def test_replaced_unit_and_escaping_alternate_are_rejected(self):
        for value in ("..", "../other", "/unrelated/master"):
            response = self.request(CASE, {"log": str(self.log), "revision": self.digest, "test": TEST,
                                    "alt_master_out": "1", "path_alt_master_out": value})
            self.assertIn("Status: 4", response)
        self.unit.rename(self.base / "elsewhere")
        self.unit.symlink_to(self.base / "elsewhere")
        self.assertIn("Status: 403", self.request(REMASTER, self.batch))
        self.assertFalse(self.records.exists())

    def test_manual_log_redirect_plus_paths_and_duplicate_fields(self):
        response = self.request(REMASTER, {"submit": "Get log file", "log": str(self.log)})
        self.assertIn("Status: 303", response)
        self.assertIn("Location: remaster-test.cgi?log=", response)
        self.assertIn("summary%2Ba.log", response)
        self.assertIn(TEST, self.request(LOG, {"log": str(self.log).replace("+", " ")}, get=True))
        self.assertIn("Status: 403", self.request(LOG, {"log": str(self.log)}, get=True,
                                                  CTI_LEGACY_ARTIFACT_ROOTS=str(self.work)))
        self.assertIn("Status: 400", self.request(CASE, {"log": str(self.log), "arg": "../a"}, get=True))

    def test_failed_transport_and_ambiguous_unit_selection(self):
        self.assertIn("Status: 502", self.request(RERUN, self.fields, EXIT_CODE="3"))
        with self.assertRaises(ValueError):
            rerun_options({"OPTIONS_FILE": "a"}, ["Lang/a-b/test.c", "Lang/a_b/test.c"])

    def test_no_options_sentinel_is_never_sourced(self):
        with self.assertRaisesRegex(ValueError, "No saved options"):
            rerun_options({"OPTIONS_FILE": "no_options_file"}, [TEST])
        actual = rerun_options({"OPTIONS_FILE": "no_options_file", "OPTIONSFILE2": "/site/only.opt"}, [TEST])
        self.assertTrue(actual.startswith(". /site/only.opt\n"))


if __name__ == "__main__":
    unittest.main()
