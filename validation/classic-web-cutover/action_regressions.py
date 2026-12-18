"""Exercise the Classic action handoff in disposable roots and a local browser."""

from html import unescape
import json
import os
from pathlib import Path
import runpy
from secrets import token_urlsafe
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.classic_details import action_link, artifact_bytes, case_id
from cti.classic_files import ClassicFiles, File
from cti.classic_navigation import SCHEMA, action_file_key, action_links, link_key
from cti.serve import make_server
from cti.store import Store, atomic_write, canonical, sha256
from lib.cti_dashboard_metadata import links_digest

ACTIONS = {"rerun": "rerun_test", "remaster": "remaster-test"}
CASE = "chk_test_errors"


def cgi(endpoint, log, index, post=None, **fields):
    query = urlencode({"log": log, **(post if post is not None else fields)})
    env = dict(os.environ, CTI_LEGACY_ARTIFACT_ROOTS=str(log.parent.parent.parent),
               OPENCTI_NAVIGATION_FILE=str(index), REQUEST_METHOD="POST" if post is not None else "GET",
               QUERY_STRING="" if post is not None else query, CONTENT_LENGTH=str(len(query)),
               CONTENT_TYPE="application/x-www-form-urlencoded")
    env.pop("CTI_CLASSIC_ACTIONS", None)
    return subprocess.check_output([sys.executable, "-B", ROOT / f"www/cgi-bin/{endpoint}.cgi"], env=env,
                                   input=query if post is not None else "", text=True, cwd=ROOT)


class ActionRouting(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        self.index = root / "private.json"
        self.log = root / "logs/fri/summary.log"
        self.log.parent.mkdir(parents=True)
        work = root / "work"
        (work / "Regression/Sample").mkdir(parents=True)
        (work / "TMEnv").write_text('export EXT_TO_FE="c:cc"\n')
        self.log.write_text(f"# TEST_WORK_DIR --> {work}\n# END OF HEADER\n"
                            "# Total Number of OUTPUT DIFFERENCE FAILURES = 1\nRegression/Sample/fail.c\n")
        self.old = {"revision": sha256(self.log.read_bytes()), "submit": "Start rerun"}
        links = {link_key("registry", role): f"https://site.example/registries#{role}" for role in ("options", "results")}
        detail = "https://site.example/classic-failure-details?schedule=demo&case=" + "a"*64
        self.targets = {action: action_link(detail, action, "b"*64) for action in ACTIONS}
        links.update({link_key(action, self.log): url for action, url in self.targets.items()})
        identity = action_file_key(self.log.stat(), self.old["revision"])
        links.update({link_key(action + "-file", identity): url for action, url in self.targets.items()})
        self.navigation = {"schema": SCHEMA, "links": links, "links_sha256": links_digest(links)}
        self.index.write_text(json.dumps(self.navigation))

    def test_review_only_links_and_pending_posts(self):
        body = unescape(cgi("get-log-file", self.log, self.index))
        for action, endpoint in ACTIONS.items():
            url = self.targets[action]
            self.assertIn(url, body)
            self.assertNotIn(endpoint + ".cgi", body)
            response = cgi(endpoint, self.log, self.index)
            self.assertTrue(response.startswith("Status: 303 See Other\nLocation: " + url + "\n"), response)
            self.assertTrue(cgi(endpoint, self.log, self.index, ALL="1").startswith("Status: 409"))
            self.assertTrue(cgi(endpoint, self.log, self.index, post=self.old).startswith("Status: 409"))
        lookup = cgi(ACTIONS["remaster"], self.log, self.index, post={"submit": "Get log file"})
        self.assertIn("Location: " + self.targets["remaster"] + "\n", lookup)
        case = cgi(CASE, self.log, self.index, arg="Regression/Sample/fail.c")
        self.assertIn(self.targets["remaster"], unescape(case))
        self.assertNotIn('name="remaster"', case)
        self.assertTrue(cgi(CASE, self.log, self.index, post=self.old).startswith("Status: 409"))
        self.assertEqual(self.old["revision"], sha256(self.log.read_bytes()))

    def test_rollover_or_damaged_routing_never_reopens_writes(self):
        del self.navigation["links"][link_key("remaster", self.log)]
        self.log.write_text("Reused weekday slot\n")
        for content, status in ((None, 409), (json.dumps(self.navigation), 503), ("{", 503), ("", 503)):
            if content:
                self.index.write_text(content)
            elif content == "":
                self.index.unlink()
            for page in [CASE, *ACTIONS.values()]:
                response = cgi(page, self.log, self.index, post=self.old)
                self.assertTrue(response.startswith("Status: " + str(status)), response)
                self.assertIn("Cache-Control: no-store", response)

    def test_alternate_root_alias_cannot_restore_writes(self):
        alias = self.log.parents[2] / "alias"
        alias.symlink_to(self.log.parents[2], target_is_directory=True)
        alternate = alias / "logs/fri/summary.log"
        self.assertTrue(alternate.samefile(self.log))
        for endpoint in [CASE, *ACTIONS.values()]:
            response = cgi(endpoint, alternate, self.index, post=self.old)
            self.assertTrue(response.startswith("Status: 409"), response)


class SummaryEligibility(unittest.TestCase):
    totals = "# TOTAL TESTS=1,  PASS=0,  FAIL=1,  RUNNING=0\n"
    case = "Regression/Sample/fail.c"
    section = f"# Total Number of OUTPUT DIFFERENCE FAILURES = 1\n{case}\n"
    end = "# End Time was Friday\n"

    def check_routes(self, summary, eligible=False):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            log = root / "summary.log"
            log.write_text("# END OF HEADER\n" + summary)
            digest = sha256(log.read_bytes())
            identifier = case_id(str(log), digest, self.case)
            schedule = SimpleNamespace(classic_url="https://site.example",
                                       schedules={"demo": {"schema": "opencti.classic-schedule/v1", "rows": []}})
            details = Mock()
            details.href.return_value = "/classic-failure-details?schedule=demo&case=" + identifier
            details.paths = {"demo": root}
            details.captured_case.return_value = {"log": str(log), "log_sha256": digest,
                                                  "test": self.case, "type": "OUTPUT DIFFERENCE FAILURES"}
            details.reruns.attempts = {("demo", identifier): "a" * 64}
            details.reruns.view.return_value = {"attempt": "a" * 64}
            failures = SimpleNamespace(paths={}, bindings=dict, schedules=schedule, details=details)
            files = ClassicFiles([str(root)], schedule, failures)
            links, cases, _ = files.log_links("demo", File("log", str(log)), log.read_bytes(), 0)
            self.assertEqual(set(links) & set(ACTIONS), set() if eligible else set(ACTIONS))
            self.assertTrue({"rerun_review", "promotion_review"} <= cases[0].keys())
            if eligible:
                self.assertEqual(len(list(action_links("demo", files, details, False))), 2)
            else:
                with self.assertRaisesRegex(ValueError, "finished single-case"):
                    list(action_links("demo", files, details, False))
            self.assertEqual(sha256(log.read_bytes()), digest)

    def test_complete_single_failure(self):
        self.check_routes(self.totals + self.section + self.end, eligible=True)

    def test_unprinted_pass_or_running_test_keeps_campaign_controls(self):
        self.check_routes("# TOTAL TESTS=2, PASS=1, FAIL=1, RUNNING=0\n" + self.section + self.end)
        self.check_routes("# TOTAL TESTS=2, PASS=0, FAIL=1, RUNNING=1\n" + self.section +
                          "# At noon, there is 1 unit running\n")

    def test_partial_and_inconsistent_reports_keep_campaign_controls(self):
        for summary in (
            self.section + self.end, self.totals + self.section,
            self.totals * 2 + self.section + self.end,
            self.totals + self.section.replace("= 1", "= 2") + self.end,
            self.totals + self.section + self.case + "\n" + self.end,
            self.totals + self.section + "# At noon, there is 1 unit running\n" + self.end,
            self.totals + self.section + "# Total Number of PASSES = 1\npass.c\n" + self.end,
        ):
            with self.subTest(summary=summary):
                self.check_routes(summary)


def docker_check(root):
    fixture = runpy.run_path(str(ROOT / "validation/classic-baseline-promotion/check.py"))
    image, platform = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}",
         os.environ.get("CTI_CLASSIC_RERUN_IMAGE", "opencti:b06-regression")], text=True).split()
    assert platform == "linux/arm64"
    store = Store.create(root / "store")
    packet = fixture["PROGRESS"]["packet"]()
    entries = fixture["archive_entries"](packet)
    checkout = fixture["repository"](root, entries)
    drafts, adoption, config = root / "drafts", root / "adoption", root / "config.json"
    drafts.mkdir(mode=0o700)
    atomic_write(config, canonical({"checkout": str(checkout), "state": str(adoption), "drafts": str(drafts),
                                    "client_token": token_urlsafe(32)}), mode=0o600)
    plan = fixture["resolve_plan"](store, packet, image, late=("TESTS=a_failure.c",), native_only=True)
    attempt = fixture["attempt"](store, plan, "before")
    assert attempt["tag"] == "DiffPgmOut"
    schedule, failures, archive, cases, master = fixture["RERUN"]["classic_fixture"](root, entries, fixture["ACTUAL"])
    saved = {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()}
    head = (store.root / "head.json").read_bytes()
    logs = []
    for case in cases:
        record = json.loads((archive / "cases" / (case + ".json")).read_bytes())
        log = Path(record["log"])
        log.parent.mkdir(parents=True)
        log.write_bytes(artifact_bytes(archive, record["artifacts"][0]))
        logs.append(log)
    case, log = cases[0], logs[0]
    # A site with explicit compatibility forms keeps each unqualified action.
    legacy = json.loads(schedule.read_text())
    legacy["schema"] = "opencti.classic-schedule/v1"
    schedule.write_text(json.dumps(legacy))
    binding = f"demo={case}={attempt['id']}"
    args = dict(classic_schedules=[f"demo={schedule}"], classic_failures=[f"demo={failures}"],
                classic_details=[f"demo={archive}"], classic_artifact_roots=[str(root / "classic")],
                classic_rerun=[f"demo={key}={attempt['id']}" for key in cases],
                legacy_url="https://site.example/CTI", enable_launcher=True,
                enable_classic_promotion=True, adoption_config=config)
    with make_server(0, store.root, **args) as server:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        export = [sys.executable, "-B", "-m", "cti.classic_navigation", "--base", origin,
                  "--classic-schedule", f"demo={schedule}", "--classic-failures", f"demo={failures}",
                  "--classic-details", f"demo={archive}", "--classic-artifact-root", root / "classic",
                  "--action-state", store.root, "--enable-classic-promotion", "--classic-rerun"]
        index = root / "links.json"
        for mismatch in cases[1:]:
            result = subprocess.run([*export, binding.replace(case, mismatch)], cwd=ROOT, capture_output=True)
            assert result.returncode == 2 and not result.stdout, result.stderr
        index.write_bytes(subprocess.check_output([*export, binding], cwd=ROOT))
        links = json.loads(index.read_text())["links"]
        from cti.classic_links import file_key
        for path, fallback in zip(logs, [set(), {"rerun", "remaster"}, {"remaster"}]):
            endpoint = "/v1/classic-files/demo/" + file_key("log", str(path))
            response = server.resolver(endpoint, "", {}).read()
            assert response["links"].keys() & ACTIONS.keys() == fallback
            overflow = server.resolver(endpoint, "page=2", {}).read()
            assert overflow["links"].keys() >= ACTIONS.keys()
        summary = links[link_key("log", log)]
        targets = [links[link_key(action, log)] for action in ACTIONS]
        body = unescape(cgi("get-log-file", log, index))
        for url in targets:
            assert url in body and str(root) not in url and attempt["id"] in url
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = dict(os.environ)
            env.setdefault("CTI_CHROME_PATH", fixture["PROGRESS"]["DEFAULT_CHROME"])
            subprocess.run(["node", HERE / "action_reviews.cjs", summary, *targets, log, sha256(master)],
                           env=env, cwd=ROOT, timeout=75, check=True)
        finally:
            server.shutdown()
            thread.join()
    assert head == (store.root / "head.json").read_bytes()
    assert all(path.read_bytes() == raw for path, raw in saved.items())
    assert master == (checkout / fixture["MASTER"]).read_bytes()
    assert not list((adoption / "staging").iterdir())
    return {"platform": platform, "single_case_review": list(ACTIONS), "rerun_preview_verified_master": True,
            "git_promotion_preview_only": True, "index_rejected_mismatched_master_and_actual": True,
            "changed_attempt_and_reused_log_blocked": True, "archive_store_and_git_master_unchanged": True}


if __name__ == "__main__":
    if sys.argv[1:] == ["--docker"]:
        with TemporaryDirectory(prefix="classic-actions-") as directory:
            print(json.dumps(docker_check(Path(directory).resolve()), indent=2))
    else:
        unittest.main()
