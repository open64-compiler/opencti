"""Qualify each native adapter through the common observation boundary."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti import phase_worker
from cti.harness_result import verify_return
from cti.replay import work_packet
from cti.adapters.native_dsl import resolve_case
from cti.adapters.native_recipe import build_recipe
from cti.adapters.regression_catalog import ResolutionError
from cti.native_harness import observation
from cti.snapshots import Entry, pack
from tools.cti_session.runtime import extract_tree
from cti.store import canonical, sha256


def options(**values):
    return {name: {"value": value, "origin": "fixture"} for name, value in values.items()}


class HarnessContracts(unittest.TestCase):
    def test_worker_return_cannot_substitute_a_command_inside_an_accepted_phase(self):
        recipe = {"unit": "Regression/Sample", "phases": [{"name": "compile", "argv": [["/usr/bin/cc"]]}]}
        archive = pack({"work/Regression/Sample/main.c": Entry(0o644, b"int main(void) {}\n")})
        digest = sha256(canonical(recipe))
        report = {"recipe_sha256": digest, "archive_sha256": sha256(archive), "verdict": "passed",
                  "phases": [{"phase": "compile", "steps": [{"argv": ["/usr/bin/cc"]}]}]}
        _, files = verify_return(recipe, digest, canonical(report), archive)
        self.assertIn("main.c", files)
        report["phases"][0]["steps"][0]["argv"] = ["/bin/false"]
        with self.assertRaisesRegex(ValueError, "outside the dispatched phase"):
            verify_return(recipe, digest, canonical(report), archive, cooperative_cancellation=True)

    def test_private_reconstruction_preserves_modes_environment_and_setup_order(self):
        unit = "Applications/Sample"
        prefix = f"work/{unit}/"
        archive = pack({
            prefix + "sample.env": Entry(0o644, b"export CTI_FIXTURE=original\n"),
            prefix + "sample.setup.sh": Entry(0o755, b"#!/bin/sh\n"),
            prefix + "sample.compile.sh": Entry(0o755, b"#!/bin/sh\n"),
        })
        restaged, phases = work_packet(archive, unit, "sample", {
            "support/build.sh": Entry(0o755, b"#!/bin/sh\n"),
        }, master=False)
        self.assertEqual(phases["compile"], ["sample.setup.sh", "sample.compile.sh"])
        with TemporaryDirectory() as directory:
            path = Path(directory)
            saved = path / "work.tar"
            saved.write_bytes(restaged)
            destination = path / "replay"
            destination.mkdir()
            extract_tree(saved, "work", destination, str(destination), [str(destination)])
            replay = destination / unit
            self.assertEqual((replay / "support/build.sh").stat().st_mode & 0o777, 0o755)
            self.assertEqual((replay / "sample.env").read_bytes(), b"export CTI_FIXTURE=original\n")
            self.assertIn(b". ./sample.env", (replay / "opencti-replay.env").read_bytes())

    def observe(self, recipe, entries, behavior):
        """Run actual staging and evidence collection with simulated command results."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("request", "inputs", "output"):
                (root / name).mkdir()
            inputs = root / "inputs"
            for path, entry in entries.items():
                target = inputs / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(entry.data)
                target.chmod(entry.mode)
            encoded = canonical(recipe)
            (root / "request/recipe.json").write_bytes(encoded)

            def command(argv, phase, work, environment, timeout, index):
                code, stdout, stderr = behavior(argv, phase, work, environment, index)
                logs = {"stdout": stdout, "stderr": stderr}
                result = {"argv": argv, "returncode": code, "timed_out": False,
                          "launch_error": None, "signal": None}
                for stream, contents in logs.items():
                    name = f"{phase}.{index}.{stream}"
                    (root / "output" / name).write_bytes(contents)
                    result[stream] = name
                return result

            with patch.multiple(phase_worker, IN=root / "request", OUT=root / "output",
                                INPUT=inputs, WORK=root / "output/work", run_command=command):
                phase_worker.main()
            report, files, archive = observation(root / "output", recipe, sha256(encoded), None)
            self.assertIsNotNone(archive)
            self.assertIn(recipe["stem"] + ".env", files)
            return report, files

    def test_legacy_shaped_regression_keeps_phases_and_original_master(self):
        unit = "Regression/Sample"
        source = f"groups/{unit}/Src/check.c"
        master = f"groups/{unit}/Masters/check.out"
        entries = {source: Entry(0o644, b"int main(void) {return 0;}"),
                   master: Entry(0o644, b"expected\n")}
        # An older retained plan with no driver must still select regression.
        test = {"id": unit + "/check.c", "unit": unit, "name": "check.c",
                "sources": [{"path": source, "frontend": "CC"}], "auxiliary": [],
                "options": options(CC="/opt/open64/bin/opencc", MASTER_FILE_PATH="../Masters",
                                   RUN_TESTS_CHECK_EXIT="true", RUN_TESTS_PAD_OUTPUT="false")}
        recipe = build_recipe(test, entries, native_only=True)

        def command(argv, phase, work, environment, index):
            if phase == "compare":
                self.assertEqual((work / "check.out.master").read_bytes(), b"expected\n")
                self.assertEqual((work / "check.out").read_bytes(), b"different\n")
                return 1, b"", b""
            return 0, b"different\n" if phase == "run" else b"", b""

        report, files = self.observe(recipe, entries, command)
        self.assertEqual([item["phase"] for item in report["phases"]], ["compile", "link", "run", "compare"])
        self.assertEqual((report["verdict"], report["tag"]), ("failed", "DiffPgmOut"))
        self.assertEqual(files["check.out.master"], b"expected\n")
        self.assertIn("check.compare-out.sh", files)
        del entries[master]
        missing = build_recipe(test, entries, native_only=True)
        report, _ = self.observe(missing, entries, command)
        self.assertEqual((report["verdict"], report["tag"]), ("incomplete", "NoMasterOut"))

    def test_application_validate_cannot_reuse_compile_marker(self):
        unit = "Applications/Sample"
        entries = {f"groups/{unit}/Src/Makefile": Entry(0o644, b"compile:\nvalidate:\n")}
        test = {"id": unit, "unit": unit, "name": "Sample", "driver": "application",
                "options": options(CC="/opt/open64/bin/opencc", OPT_LEVEL="2")}
        recipe = build_recipe(test, entries, native_only=True)

        def command(argv, phase, work, environment, index):
            self.assertEqual(argv[:2], ["/usr/bin/make", "compile" if phase == "compile" else "validate"])
            self.assertIn("EXTRA_FLAGS=-O2", argv)
            if phase == "compile":
                (work / "compare.results").touch()
            else:
                self.assertFalse((work / "compare.results").exists())
            return 0, b"", b""

        report, files = self.observe(recipe, entries, command)
        self.assertEqual((report["verdict"], report["tag"]), ("failed", "ExecErr"))
        self.assertIsNone(report["phases"][-1]["marker_bytes"])
        self.assertIn("Sample.run.sh", files)

    def test_script_invoker_reports_its_own_exit_and_output(self):
        unit = "ScriptSuites/Sample"
        entries = {f"groups/{unit}/Src/{name}": Entry(0o755, b"#!/bin/sh\n")
                   for name in ("case.sh", "invoke.sh")}
        test = {"id": unit + "/case.sh", "unit": unit, "name": "case.sh", "driver": "script",
                "options": options(SCRIPT_TEST_INVOKER="./invoke.sh", RUN_TESTS_CHECK_EXIT="true",
                                   OUTPUT_COMPARE="false")}
        recipe = build_recipe(test, entries, native_only=True)

        def command(argv, phase, work, environment, index):
            self.assertEqual(argv, ["./invoke.sh", "case.sh"])
            return 7, b"fixture output\n", b"fixture diagnostic\n"

        report, files = self.observe(recipe, entries, command)
        self.assertEqual((report["verdict"], report["tag"]), ("failed", "ScriptTestFailure"))
        self.assertEqual(report["phases"][0]["steps"][0]["returncode"], 7)
        self.assertEqual(files["case.out"], b"fixture output\nfixture diagnostic\n")
        self.assertIn("invoke.sh", files)

    def test_dsl_expected_diagnostic_preserves_nonzero_exit(self):
        entries = {"groups/DSL/Sample/Src/check/input.py": Entry(0o644, b"# retained DSL input\n")}
        test = resolve_case(entries, "Sample", {"name": "check", "target": "linux/amd64",
            "inputs": ["input.py"], "phases": [{"name": "frontend", "commands": [["openpy", "input.py"]],
               "diagnostic": {"stderr_contains": "unsupported shape", "exit_code": 2}}]})
        recipe = build_recipe(test, entries)

        def command(argv, phase, work, environment, index):
            self.assertEqual(phase, "frontend")
            return 2, b"", b"unsupported shape\n"

        report, files = self.observe(recipe, entries, command)
        self.assertEqual((report["verdict"], report["tag"]), ("passed", "SuccessExec"))
        phase = report["phases"][0]
        self.assertEqual((phase["disposition"], phase["steps"][0]["returncode"]), ("expected_rejection", 2))
        self.assertIn("check.frontend.sh", files)

    def test_unknown_driver_has_explicit_resolution_error(self):
        with self.assertRaises(ResolutionError) as failure:
            build_recipe({"id": "fixture", "driver": "unknown"}, {})
        self.assertEqual(failure.exception.code, "unsupported_driver")


if __name__ == "__main__":
    unittest.main()
