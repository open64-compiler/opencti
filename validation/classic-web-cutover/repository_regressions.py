"""Isolated Git repositories, local bare origin, catalog and enrollment checks."""

import json
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.adoption import git, load_config
from cti.api import APIError
from cti.repositories import register
from cti.serve import make_server
from cti.snapshots import archive_entries
from cti.store import Store, atomic_write, canonical
from cti.test_launcher import repository_tests


def commit(repo, files):
    for name, data in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data)
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", "commit", "-qm", "Fixture")
    return git(repo, "rev-parse", "HEAD").decode().strip()


class Sources(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = root = Path(temporary.name).resolve()
        self.repo = root / "site"
        git(root, "init", "-q", "-b", "main", "site")
        self.rev = commit(self.repo, {
            "cti_groups/Regression/C/Src/a.c": "int main(void){return 0;}",
            "cti_groups/Regression/C/Src/b.c": "#error no",
            "cti_groups/Regression/C/tmconfig": "UNIT_DRIVER=regression.pl\n",
            "cti_groups/ScriptSuites/A/Src/list": "script",
            "cti_groups/Applications/A/Src/Makefile.CTI": "compile:\n\tfalse\n",
            "cti_groups/Perf/one/Src/Makefile.perf": "compile:\n\tfalse\n",
            "cti_groups/Perf/two/Src/Makefile.perf": "compile:\n\tfalse\n",
            "upstream/a.c": "int a;", "upstream/b.c": "int b;"})
        git(self.repo, "tag", "qualified")
        git(root, "clone", "--bare", "-q", "site", "origin")
        git(root, "clone", "-q", "origin", "bench")
        (root / "drafts").mkdir()
        self.config = root / "config.json"
        atomic_write(self.config, canonical({"checkout": str(self.repo), "drafts": str(root / "drafts"),
                    "state": str(root / "private"), "client_token": token_hex(32),
                    "repositories": {"bench": {"checkout": str(root / "bench"), "fetch": True}}}))
        self.sources = load_config(self.config)[0].repositories

    def test_real_cti_inventory_and_perf_shared_directory(self):
        # Use the existing immutable HEAD and disposable state, never the working tree.
        self.sources.roots["cti"] = ROOT
        data = self.sources.preview("cti", "HEAD", self.sources.revision(ROOT, "HEAD"), "cti_groups", "")
        self.assertEqual(sorted(repository_tests(ROOT)), data["tests"])
        case = "Perf/ex1"
        self.sources.enroll(data["id"], [case])
        packet, origin, _ = self.sources.materialize(data["id"], {}, case)
        entries = archive_entries(packet, allow_links=True)
        self.assertEqual(origin["directory_links"]["groups/Perf/ex1/Src/bin"], "../../bin")
        helper = entries["groups/Perf/ex1/Src/bin/run_utils/run_Perf_test"]
        self.assertTrue(helper.mode & 0o100)
        self.assertEqual(helper.data, git(ROOT, "show", "HEAD:cti_groups/Perf/bin/run_utils/run_Perf_test"))

    def test_subtree_selection_and_detached_materialization(self):
        service = self.sources
        self.assertIn("refs/tags/qualified", service.refs("bench")["refs"])
        review = service.preview("bench", "HEAD", self.rev, "cti_groups", "")
        self.assertEqual(len(review["tests"]), 6)
        self.assertIn("ScriptSuites/A", review["tests"])
        enrolled = service.enroll(review["id"], ["Applications/A", "Perf/two"])
        self.assertEqual(enrolled, service.enroll(review["id"], ["Applications/A", "Perf/two"]))
        commit(self.root / "bench", {"cti_groups/Perf/two/Src/Makefile.perf": "changed"})
        with self.assertRaisesRegex(APIError, "ref changed"):
            service.preview("bench", "HEAD", self.rev, "cti_groups", "")
        (self.root / "bench").rename(self.root / "gone")
        reloaded = load_config(self.config)[0].repositories
        packet, metadata, chosen = reloaded.materialize(review["id"], {}, "Perf/two")
        self.assertEqual(metadata["revision"], self.rev)
        self.assertEqual(chosen, {"Perf/two": "Perf/two"})
        self.assertEqual(archive_entries(packet)["groups/Perf/two/Src/Makefile.perf"].data, b"compile:\n\tfalse\n")
        with self.assertRaises(APIError):
            service.materialize(review["id"], {}, "Perf/one")

    def test_git_retrieval_and_restricted_requests(self):
        service = self.sources
        updated = commit(self.repo, {"upstream/c.c": "int c;"})
        git(self.repo, "push", str(self.root / "origin"), "main")
        service.refs("bench", fetch=True)
        self.assertEqual(service.browse("bench", "refs/remotes/origin/main", "upstream")["revision"], updated)
        self.assertEqual(service.browse("bench", "HEAD", "")["revision"], self.rev)
        with self.assertRaises(APIError):
            service.refs("default", fetch=True)
        for alias, ref, path in [("site", "HEAD", ""), ("bench", "--help", ""),
                                 ("bench", "HEAD", "../site"), ("bench", "HEAD", ".git")]:
            with self.assertRaises(APIError):
                service.browse(alias, ref, path)
        one = service.preview("bench", self.rev, self.rev, "cti_groups/Regression/C/Src/a.c", "")
        self.assertEqual(one["tests"], ["Regression/C/a.c"])
        group = service.preview("bench", self.rev, self.rev, "upstream", "Regression/Imported")
        self.assertEqual(group["tests"], ["Regression/Imported/a.c", "Regression/Imported/b.c"])
        service.enroll(one["id"], one["tests"])
        with self.assertRaises(APIError):
            service.enroll(one["id"], ["Regression/C/b.c"])
        review = service.review(one["id"])
        digest = review["files"]["groups/Regression/C/Src/a.c"]["sha256"]
        atomic_write(service.directory / "blobs" / digest, b"tampered")
        with self.assertRaisesRegex(APIError, "blob changed"):
            service.materialize(one["id"], {})

    def test_ambiguous_aliases_missing_paths_and_linked_lists(self):
        alias = "cti_groups/Regression/C/tmconfig.list"
        revision = commit(self.repo, {alias: "a.c: b.c\n"})
        with self.assertRaisesRegex(APIError, "alias"):
            self.sources.preview("default", "HEAD", revision, "cti_groups/Regression/C/Src/a.c", "")
        revision = commit(self.repo, {alias: "joined.c: b.c\n"})
        with self.assertRaisesRegex(APIError, "No CTI cases"):
            self.sources.preview("default", "HEAD", revision, "cti_groups/Regression/C/Src/joined.c", "")
        (self.repo / "cti_groups/Regression/C/Src/pair.list").symlink_to("names")
        revision = commit(self.repo, {"cti_groups/Regression/C/Src/names": "a.c\n"})
        review = self.sources.preview("default", "HEAD", revision, "cti_groups/Regression/C", "")
        self.assertEqual(review["tests"], ["Regression/C/joined.c", "Regression/C/pair.list"])

    def test_registration_and_large_external_directory(self):
        git(self.root, "clone", "-q", "origin", "extra")
        register(self.config, "extra", self.root / "extra")
        original = self.config.read_bytes()
        with self.assertRaises(APIError):
            register(self.config, "extra", self.root / "extra")
        self.assertEqual(original, self.config.read_bytes())
        revision = commit(self.root / "extra", {f"gcc/case{i}.c": f"int x{i};" for i in range(280)})
        service = load_config(self.config)[0].repositories
        review = service.preview("extra", "HEAD", revision, "gcc", "Regression/GCC")
        self.assertEqual(len(review["tests"]), 280)
        service.enroll(review["id"], review["tests"])
        case = "Regression/GCC/case76.c"
        packet, _, approved = service.materialize(review["id"], {}, case=case)
        self.assertEqual(approved, {case: "Regression/GCC"})
        files = archive_entries(packet)
        self.assertEqual(files["groups/Regression/GCC/Src/case76.c"].data, b"int x76;")
        self.assertEqual(len(files), 2)

    def test_dsl_manifest_in_an_external_directory(self):
        manifest = {"schema": "opencti.open64-dsl/v1", "unit": "Example",
                    "cases": [{"name": "sample", "target": "linux/arm64", "inputs": ["example.c"],
                               "phases": [{"name": "compile", "commands": [["cc", "-c", "example.c"]]}]}]}
        revision = commit(self.repo, {"dsl/dsl.json": json.dumps(manifest),
                                      "dsl/groups/DSL/Example/Src/sample/example.c": "int x;"})
        review = self.sources.preview("default", "HEAD", revision, "dsl", "")
        self.assertEqual(review["tests"], ["DSL/Example/sample"])
        self.sources.enroll(review["id"], review["tests"])
        packet, _, _ = self.sources.materialize(review["id"], {})
        self.assertEqual(json.loads(archive_entries(packet)["dsl.json"].data), manifest)

    def browser(self):
        store = Store.create(self.root / "results")
        before = store.records()
        with make_server(0, store.root, adoption_config=self.config, enable_launcher=True) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_address[1]}"
                subprocess.run(["node", HERE / "git_sources.cjs", origin], check=True, timeout=60)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(store.records(), before)
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")


if __name__ == "__main__":
    if "--browser" in sys.argv:
        case = Sources()
        case.setUp()
        try:
            case.browser()
            print(json.dumps({"git_browser": "passed", "protected_routes": 6, "benchmark": "Perf/two",
                              "visible_without_plan": True, "submission": False}))
        finally:
            case.doCleanups()
    else:
        unittest.main()
