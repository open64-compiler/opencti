"""Exercise the tutorial runner's failure paths without contacting Docker."""

from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check


class SetupTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="tutorial paths ")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.paths = {
            "cti": str(check.ROOT), "suite": str(self.root / "suite"),
            "state": str(self.root / "results"), "adoption": str(self.root / "adoption.json"),
            "config": str(self.root / "config.json"),
        }
        # Run the guide's Bash assignments without requiring a Git checkout.
        self.guide = check.GUIDE.replace("git rev-parse --show-toplevel", "pwd -P")

    def test_setup_carries_paths_into_later_commands(self):
        lab = check.Lab(self.root)
        with patch.object(check, "GUIDE", self.guide), patch.object(lab, "shell") as initialize:
            lab.setup_repository()
        initialize.assert_called_once()
        self.assertEqual({name: lab.env[name] for name in self.paths}, self.paths)

    def test_parent_environment_cannot_replace_missing_assignments(self):
        for name in self.paths:
            line = next(line for line in self.guide.splitlines() if line.startswith(name + "="))
            guide = self.guide.replace(line + "\n", "", 1)
            with self.subTest(name=name), patch.dict(os.environ, self.paths), \
                    patch.object(check, "GUIDE", guide):
                lab = check.Lab(self.root)
                with patch.object(lab, "shell") as initialize, self.assertRaisesRegex(ValueError, name):
                    lab.setup_repository()
                initialize.assert_not_called()

    def test_incorrect_config_path(self):
        guide = self.guide.replace('config="$lab/config.json"', 'config="$lab/typo.json"')
        lab = check.Lab(self.root)
        with patch.object(check, "GUIDE", guide), patch.object(lab, "shell"), \
                self.assertRaisesRegex(ValueError, "config.*typo.json"):
            lab.setup_repository()


class CompileTest(unittest.TestCase):
    def test_observed_optimization(self):
        for flags in (["-O3"], [], ["-O2"], ["-O30"], ["-O3", "-O0"]):
            with self.subTest(flags=flags):
                argv = ["/usr/bin/gcc", *flags, "-c", "-I.", "bug15841.c"]
                report = {"phases": [{"steps": [{"argv": argv}]}]}
                files = {"observation.json": json.dumps(report)}
                if flags == ["-O3"]:
                    check.check_compile(files, "bug15841.c", "-O3")
                else:
                    with self.assertRaisesRegex(AssertionError, "bug15841.c at -O3"):
                        check.check_compile(files, "bug15841.c", "-O3")


class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.errors = StringIO()
        self.ok = subprocess.CompletedProcess([], 0, "", "")
        self.busy = subprocess.CompletedProcess([], 1, "", "container still uses image")

    def exercise(self, results, failure=None):
        def setup(lab):
            self.worker = lab.env["worker"]
            self.site = lab.env["site_worker"]
            lab.image_tags.extend([self.worker, self.site])
            if failure:
                raise failure

        with patch.object(check.DockerWorker, "require_local"), patch.object(check, "run_examples", setup), \
                patch("subprocess.run", side_effect=results) as remove, redirect_stderr(self.errors):
            try:
                check.main()
            finally:
                self.assertEqual([call.args[0] for call in remove.call_args_list],
                                 [["docker", "image", "rm", tag] for tag in (self.site, self.worker)])

    def test_success_and_absent_image(self):
        self.exercise([self.ok, subprocess.CompletedProcess([], 1, "", "No such image: worker")])
        self.assertEqual(self.errors.getvalue(), "")

    def test_cleanup_failure_fails_otherwise_successful_check(self):
        with self.assertRaises(SystemExit) as outcome:
            self.exercise([self.busy, self.ok])
        self.assertEqual(outcome.exception.code, 1)
        self.assertIn(self.site, self.errors.getvalue())
        self.assertIn("container still uses image", self.errors.getvalue())

    def test_interruption_preserved_after_both_cleanup_failures(self):
        interrupt = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt) as outcome:
            self.exercise([subprocess.TimeoutExpired("docker", 5), OSError("offline")], interrupt)
        self.assertIs(outcome.exception, interrupt)
        for message in (self.site, "timed out", "offline", f"for {self.worker} ("):
            self.assertIn(message, self.errors.getvalue())

    def test_original_failure_preserved(self):
        with self.assertRaisesRegex(AssertionError, "unexpected verdict"):
            self.exercise([self.busy, self.ok], AssertionError("unexpected verdict"))
        self.assertIn(self.site, self.errors.getvalue())

    def test_termination_during_build(self):
        def interrupted_build(*args, **kwargs):
            check.terminate(signal.SIGTERM, None)

        with patch.object(check.DockerWorker, "require_local"), \
                patch.object(check.Lab, "shell", interrupted_build), \
                patch("subprocess.run", return_value=self.busy) as remove, \
                redirect_stderr(self.errors), self.assertRaises(SystemExit) as outcome:
            check.main()
        self.assertEqual(outcome.exception.code, 143)
        remove.assert_called_once()
        self.assertIn(remove.call_args.args[0][-1], self.errors.getvalue())


if __name__ == "__main__":
    unittest.main()
