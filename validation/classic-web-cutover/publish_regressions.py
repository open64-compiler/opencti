"""Exercise publication against isolated bare repositories. No network credentials or services."""

import base64
import json
from pathlib import Path
import runpy
from secrets import token_urlsafe
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adoption import git, git_file
from cti.enrollment import preview
from cti.git_publish import publish
from cti.registries import registry
from cti.store import atomic_write, canonical, sha256

DEMO = runpy.run_path(str(ROOT / "tools/add-test-demo"))


class Publication(unittest.TestCase):
    def setUp(self):
        context = TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name).resolve()
        self.service, self.generation, _ = DEMO["create_demo"](self.root / "suite")
        self.checkout = self.service.checkout
        self.base = self.service.head()
        self.remote = self.root / "local origin.git"
        git(self.root, "clone", "--quiet", "--bare", "--no-local", "--", str(self.checkout), str(self.remote))
        git(self.checkout, "remote", "add", "origin", str(self.remote))
        self.refs = git(self.remote, "show-ref")
        self.config = self.root / "adoption.json"
        atomic_write(self.config, canonical({"checkout": str(self.checkout), "drafts": str(self.service.drafts),
                                            "state": str(self.service.root), "client_token": token_urlsafe(32)}),
                     mode=0o600)

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", "-m", "cti.git_publish", "--adoption-config", self.config,
                                 "--generation", self.generation, *args], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0 if success else 2, result.stderr)
        if success:
            return json.loads(result.stdout)
        self.assertFalse(result.stdout)
        return result.stderr

    def test_upload_publishes_only_reviewed_files_and_preserves_both_checkouts(self):
        data = b"int main(void) { return 0; }\r\n"
        request = {"unit": "Regression/Existing", "mode": "compile", "email": "private@example.invalid",
                   "sources": [{"name": "added.c", "content_base64": base64.b64encode(data).decode()}]}
        review = preview(self.service, request, registry("options"))
        self.generation = review["id"]
        self.service.apply(self.generation)
        stage = self.service.select(self.generation)
        (self.checkout / "private.txt").write_text("unrelated")
        git(self.checkout, "add", "private.txt")
        index = git(self.checkout, "write-tree")
        proposed = self.cli()
        self.assertEqual(proposed["status"], "preview")
        self.assertEqual(proposed["branch"], "opencti/review-" + self.generation)
        self.assertIn("Preview", self.cli("--approve", self.generation, success=False))
        self.assertEqual(git(self.remote, "show-ref"), self.refs)
        approved = self.cli("--approve", proposed["approval"])
        commit = approved["commit"]
        self.assertEqual(git(self.remote, "rev-parse", proposed["branch"]).decode().strip(), commit)
        self.assertEqual(git(self.remote, "rev-parse", commit + "^").decode().strip(), self.base)
        paths = git(self.remote, "diff", "--name-only", self.base, commit).decode().splitlines()
        self.assertEqual(sorted(paths), sorted(row["path"] for row in review["changes"]))
        self.assertEqual(git(self.remote, "show", commit + ":cti_groups/Regression/Existing/Src/added.c"), data)
        self.assertNotIn(request["email"].encode(), git(self.remote, "cat-file", "commit", commit))
        self.assertIn("already exists", self.cli("--approve", proposed["approval"], success=False))
        self.assertIn(self.refs, git(self.remote, "show-ref"))
        self.assertEqual(git(self.checkout, "write-tree"), index)
        self.assertEqual(self.service.head(), self.base)
        self.assertEqual(self.service.select(self.generation), stage)
        self.assertEqual(git(stage, "rev-parse", "HEAD").decode().strip(), self.base)

    def test_promotion_revalidates_source_before_publication(self):
        source = "cti_groups/Regression/Existing/Src/existing.c"
        path = DEMO["EXISTING_MASTER"]
        before = DEMO["BASE_FILES"][path]
        change = DEMO["change"]("master", path, b"observed\n", sha256(before))
        review = self.service.prepare(
            {"backend": "git", "family": "regression", "base_revision": self.base,
             "unit": "Regression/Existing", "changes": [change]},
            promotion={"source_path": source, "source_before": git_file(self.checkout, self.base, source)[0],
                       "candidate_sha256": sha256(b"observed\n"), "reviewer": "Operator", "reason": "Test"})
        key = review["id"]
        self.service.apply(key)
        approval = publish(self.service, key)["approval"]
        (self.checkout / source).write_text("unexpected change")
        with self.assertRaisesRegex(ValueError, "source differs"):
            publish(self.service, key, approval)
        (self.checkout / source).write_bytes(DEMO["BASE_FILES"][source])
        commit = publish(self.service, key, approval)["commit"]
        self.assertEqual(git(self.remote, "show", f"{commit}:{path}"), b"observed\n")
        self.assertEqual(git(self.remote, "show", f"{self.base}:{path}"), before)
        self.assertEqual((self.checkout / path).read_bytes(), before)

    def test_perf_draft_preserves_executable_mode(self):
        name = "cti_groups/Perf/Example/Src/run.py"
        script = b"#!/usr/bin/env python3\nprint('ok')\n"
        change = {**DEMO["change"]("source", name, script), "mode": 0o755}
        key = self.service.prepare({"backend": "git", "family": "benchmark", "unit": "Perf/Example",
                                    "base_revision": self.base, "changes": [change]})["id"]
        self.service.apply(key)
        result = publish(self.service, key, publish(self.service, key)["approval"])
        self.assertEqual(git_file(self.remote, result["commit"], name),
                         ({"sha256": sha256(script), "mode": 0o755}, script))

    def test_unready_withdrawn_damaged_or_unowned_edits_cannot_publish(self):
        self.cli(success=False)
        self.service.apply(self.generation)
        approval = self.cli()["approval"]
        stage = self.service.select(self.generation)
        extra = stage / "private.txt"
        extra.write_text("unreviewed")
        self.assertIn("Unowned", self.cli("--approve", approval, success=False))
        extra.unlink()
        plan = self.service.paths(self.generation)[0]
        saved = plan.read_bytes()
        plan.write_bytes(saved.replace(b"cti_groups/", b"../outside/"))
        self.cli("--approve", approval, success=False)
        plan.write_bytes(saved)
        self.service.rollback(self.generation)
        self.cli("--approve", approval, success=False)
        self.assertEqual(git(self.remote, "show-ref"), self.refs)

    def test_approval_pins_origin_and_rejects_multiple_destinations(self):
        self.service.apply(self.generation)
        approval = self.cli()["approval"]
        other = self.root / "other.git"
        git(self.root, "clone", "--bare", "--no-local", "--", str(self.remote), str(other))
        git(self.checkout, "remote", "set-url", "origin", str(other))
        self.assertIn("Preview", self.cli("--approve", approval, success=False))
        git(self.checkout, "remote", "set-url", "--push", "origin", str(self.remote))
        self.assertIn("single matching", self.cli("--approve", approval, success=False))
        self.assertEqual(git(self.remote, "show-ref"), self.refs)
        self.assertEqual(git(other, "show-ref"), self.refs)

    def test_unpublished_local_history_cannot_escape(self):
        git(self.remote, "update-ref", "-d", "HEAD")
        self.service.apply(self.generation)
        approval = self.cli()["approval"]
        self.assertIn("origin branch tip", self.cli("--approve", approval, success=False))
        self.assertFalse(git(self.remote, "for-each-ref"))

    def test_competing_publisher_cannot_be_overwritten_even_by_fast_forward(self):
        self.service.apply(self.generation)
        proposed = publish(self.service, self.generation)
        branch = "refs/heads/" + proposed["branch"]

        def race(repo, *args, **kwargs):
            if args[0] == "push":
                git(self.remote, "update-ref", branch, self.base)
            return git(repo, *args, **kwargs)

        with patch("cti.git_publish.git", race), self.assertRaises(ValueError):
            publish(self.service, self.generation, proposed["approval"])
        self.assertEqual(git(self.remote, "rev-parse", branch).decode().strip(), self.base)


if __name__ == "__main__":
    unittest.main()
