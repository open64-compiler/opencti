"""Regression history, approval, and reuse of H20 reservations."""

import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cti import post_build
from cti.catalog import Catalog, identity
from cti.store import Store
from validation.phase1.acceptance import read_json, service


class PostBuildTests(unittest.TestCase):
    def test_source_gemm_reuses_laptop_output_and_stages_only_h20_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            groups = root / "groups"
            source = groups / post_build.GEMM_SOURCE.parent
            case = source / "tests/gemm/case.mk"
            case.parent.mkdir(parents=True)
            case.write_text("gemm_SOURCES := selected.cu\n")
            (source / "pilot_gemm.py").write_text("model_source = True\n")
            (source / "gemm-openpy").mkdir()
            (source / "selected.cu").write_bytes(b"old staged CUDA\n")
            (source / post_build.GEMM_RECIPE).write_text(
                'target="$OPEN64_GEMM_OUTPUT_ROOT/gemm.test/selected"\n'
                'mkdir -p "$target"\n'
                'printf "openpy ran\\n" > "$target/openpy.log"\n'
                'printf "fresh CUDA\\n" > "$target/selected.cu"\n'
                'printf "whirl2c ran\\n" > "$target/whirl2c.log"\n'
            )
            (groups / "artifacts").mkdir()
            generated = groups / "artifacts/recent.log"
            generated.write_text("outside the suite\n")
            store = Store.create(root / "state")
            campaign = "open64-revisions:Test"
            args = SimpleNamespace(
                groups=groups, options=None, tests=root / "test-list", gemm_kernel=None, timeout=60,
                revision="a" * 40, campaign="Test", h20_host="site", h20_profile="h20", h20_node="node",
                h20_staging="/staging", h20_nvcc="/usr/bin/nvcc",
            )

            def h20(_, staged, __, ___):
                self.assertEqual((staged / post_build.GEMM_SOURCE).read_bytes(), b"fresh CUDA\n")
                for name in post_build.GEMM_HOST_INPUTS:
                    self.assertFalse((staged / post_build.GEMM_SOURCE.parent / name).exists())
                self.assertFalse((staged / "artifacts").exists())
                if h20_driver.call_count == 1:
                    raise ValueError("interrupted H20 attempt")
                return "SuccessExec", {"compare.results": b""}, b"H20 verified"

            with patch.object(post_build, "h20_result", side_effect=h20) as h20_driver:
                with self.assertRaisesRegex(ValueError, "interrupted H20"):
                    post_build.run(args, store, campaign, [post_build.GEMM], "first")
                generated.write_text("a newer artifact\n")
                report = post_build.run(args, store, campaign, [post_build.GEMM], "retry")
                self.assertEqual(report["passed"], 1)
                self.assertEqual(report["gemm_pipeline"], "openpy")
                self.assertEqual(h20_driver.call_count, 2)

            output = Path(report["run_files"])
            self.assertEqual(len(list(output.glob("attempt-*/gemm-compiler/gemm.*"))), 1)
            self.assertEqual((source / "selected.cu").read_bytes(), b"old staged CUDA\n")
            catalog = Catalog(store)
            attempt = identity("attempt", [campaign, args.revision, post_build.GEMM, "original"])
            phases = catalog.attempt_data(attempt, "phases", "")["items"]
            self.assertEqual([item["outcome"] for item in phases], ["passed"] * 3)
            self.assertEqual(phases[0]["phase"], "Laptop OpenPy and CUDA emission")
            files = catalog.attempt_data(attempt, "artifacts", "")["entries"]
            self.assertTrue({"pilot_gemm.py", "openpy.log", "whirl2c.log", "selected.cu"}
                            <= {file["path"] for file in files})

            args.revision = "b" * 40
            (source / post_build.GEMM_RECIPE).write_text(
                'target="$OPEN64_GEMM_OUTPUT_ROOT/gemm.test/selected"\n'
                'mkdir -p "$target"\n'
                'printf "openpy failed\\n" > "$target/openpy.log"\n'
                'exit 1\n'
            )
            with patch.object(post_build, "h20_result") as h20_driver:
                report = post_build.run(args, store, campaign, [post_build.GEMM], "failed compile")
                self.assertEqual(report["failed"], 1)
                h20_driver.assert_not_called()
            catalog = Catalog(store)
            attempt = identity("attempt", [campaign, args.revision, post_build.GEMM, "original"])
            phases = catalog.attempt_data(attempt, "phases", "")["items"]
            self.assertEqual([item["outcome"] for item in phases], ["failed", "not_run", "not_run"])

    def test_two_h20_cases_keep_separate_results_and_resume_generated_kernels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            groups = root / "groups"
            source = groups / post_build.H20_SRC
            for case in ("gemm", "softmax_strict", "softmax_compare"):
                spec = source / "tests" / case / "case.mk"
                spec.parent.mkdir(parents=True)
                spec.write_text(f"{case}_SOURCES := selected.cu\n")
            (source.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
            for name in ("Makefile.CTI", "run-cti-test.sh", "run_h20_softmax.sh"):
                (source / name).touch()
            (source / "gemm-openpy").mkdir()
            for name, recipe, generated in (
                ("gemm", post_build.GEMM_RECIPE, "selected/selected.cu"),
                ("softmax", post_build.SOFTMAX_RECIPE, "strict_softmax.cu"),
            ):
                (source / f"pilot_{name}.py").write_text(f"model = {name!r}\n")
                (source / recipe).write_text(
                    f'target="$OPEN64_{name.upper()}_OUTPUT_ROOT/{name}.test/{generated}"\n'
                    'mkdir -p "$(dirname "$target")"\n'
                    f'printf "%s" "{name} CUDA" > "$target"\n'
                    'touch "$(dirname "$target")/openpy.log" "$(dirname "$target")/whirl2c.log"\n'
                )
            for kernel in (post_build.GEMM_SOURCE, post_build.SOFTMAX_SOURCE):
                (groups / kernel).write_text("previous staged CUDA")
            fixed_list = groups / "opencti-tests.txt"
            fixed_list.write_text(f"{post_build.GEMM}\n{post_build.SOFTMAX}\n")
            cases = post_build.fixed_tests(fixed_list)
            store = Store.create(root / "state")
            args = SimpleNamespace(
                groups=groups, options=None, tests=fixed_list, gemm_kernel=None, timeout=60,
                revision="a" * 40, campaign="ai optimization", h20_host="site", h20_profile="h20", h20_node="node",
                h20_staging="/staging", h20_nvcc="/usr/bin/nvcc",
            )
            campaign = "open64-revisions:" + args.campaign
            calls = []

            def h20(_, packet, __, case):
                staged = packet / post_build.H20_SRC
                self.assertEqual(set(item.name for item in (staged / "tests").iterdir()), {case})
                self.assertFalse((staged / "pilot_gemm.py").exists())
                self.assertFalse((staged / "pilot_softmax.py").exists())
                if case == "gemm":
                    self.assertEqual((packet / post_build.GEMM_SOURCE).read_text(), "gemm CUDA")
                else:
                    self.assertEqual((packet / post_build.SOFTMAX_SOURCE).read_text(), "softmax CUDA")
                calls.append(case)
                if calls == ["gemm", "softmax_strict"]:
                    raise ValueError("interrupted while collecting softmax")
                return "SuccessExec", {"compare.results": b""}, b"H20 verified"

            with patch.object(post_build, "h20_result", side_effect=h20):
                with self.assertRaisesRegex(ValueError, "collecting softmax"):
                    post_build.run(args, store, campaign, cases, "first")
                report = post_build.run(args, store, campaign, cases, "retry")
                self.assertEqual(post_build.run(args, store, campaign, cases, "reuse"), report)
            self.assertEqual(calls, ["gemm", "softmax_strict"] * 2)
            self.assertEqual((report["total"], report["passed"], report["failed"]), (2, 2, 0))
            self.assertEqual(set(report["h20_kernel_sha256"]), set(cases))
            outputs = Path(report["run_files"])
            self.assertEqual(len(list(outputs.glob("attempt-*/gemm-compiler/gemm.*"))), 1)
            self.assertEqual(len(list(outputs.glob("softmax_strict/attempt-*/softmax-compiler/softmax.*"))), 1)
            self.assertEqual((groups / post_build.SOFTMAX_SOURCE).read_text(), "previous staged CUDA")
            catalog = Catalog(store)
            for case in cases:
                attempt = identity("attempt", [campaign, args.revision, case, "original"])
                self.assertEqual(catalog.attempt_data(attempt, None, "")["raw_tag"], "SuccessExec")
                phases = catalog.attempt_data(attempt, "phases", "")["items"]
                self.assertEqual([phase["outcome"] for phase in phases], ["passed"] * 3)

    def test_reference_change_and_page_refresh(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            groups = root / "groups"
            case = groups / "CUDA/h20/Src/tests/gemm/case.mk"
            case.parent.mkdir(parents=True)
            case.write_text("gemm_SOURCES := selected.cu\n")
            kernel = root / "generated.cu"
            kernel.write_text("reference kernel\n")
            store = Store.create(root / "state")
            campaign = "open64-revisions:Test"
            args = SimpleNamespace(groups=groups, options=None, tests=root / "test-list", gemm_kernel=kernel,
                                   revision="a" * 40, campaign="Test", h20_host="site", h20_profile="h20",
                                   h20_node="node", h20_staging="/staging", h20_nvcc="/usr/bin/nvcc")
            outcomes = [("SuccessExec", {"compare.results": b""}, b"pass"),
                        ("GemmFailed", {"stderr.log": b"mismatch"}, b"failed")]
            with service(store) as url, patch.object(post_build, "h20_result", side_effect=outcomes) as driver:
                first = post_build.run(args, store, campaign, [post_build.GEMM], "first")
                self.assertEqual(post_build.result_code(first), 2)
                post_build.approve(args, store, campaign)
                self.assertTrue(read_json(url, "/v1/runs")["items"][0]["approved_reference"])
                reused = post_build.run(args, store, campaign, [post_build.GEMM], "repeat baseline")
                self.assertEqual(reused["status"], "approved_reference")
                self.assertEqual(post_build.result_code(reused), 0)
                args.revision = "b" * 40
                kernel.write_text("candidate kernel\n")
                second = post_build.run(args, store, campaign, [post_build.GEMM], "second")
                self.assertEqual(post_build.result_code(second), 1)
                self.assertEqual(second["new_regressions"], [post_build.GEMM])
                self.assertEqual(second["reference"]["revision"], "a" * 40)
                self.assertEqual(post_build.run(args, store, campaign, [post_build.GEMM], "retry"), second)
                self.assertEqual(driver.call_count, 2)
                post_build.approve(args, store, campaign)
                run = read_json(url, "/v1/runs")["items"][0]
                self.assertEqual(run["totals"], [1, 0, 1])
                self.assertTrue(run["approved_reference"])
                self.assertEqual(run["regression"]["reference"]["revision"], "a" * 40)
                self.assertEqual(run["regression"]["new_regressions"], 1)
                case.write_text("changed test inputs\n")
                args.revision = "c" * 40
                with self.assertRaisesRegex(ValueError, "test inputs changed"):
                    post_build.run(args, store, campaign, [post_build.GEMM], "third")

    def test_gemm_retry_resumes_saved_reservation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            attempt = root / "h20" / "recorded"
            attempt.mkdir(parents=True)
            (attempt / "request.json").write_text('{"profile":"h20"}')
            (attempt / "reservation.json").write_text(json.dumps(
                {"state": "completed", "allocation": "released", "slurm": {"exit_code": 0}},
            ))
            (attempt / "stdout.log").write_bytes(b"[gemm] PASS\n")
            (attempt / "stderr.log").write_bytes(b"")
            (attempt / "compare.results").write_bytes(b"")
            args = SimpleNamespace(h20_host="site", h20_profile="h20", timeout=60)
            with patch.object(post_build.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
                tag, artifacts, _ = post_build.h20_result(args, root / "groups", root)
                self.assertEqual(tag, "SuccessExec")
                self.assertEqual(artifacts["compare.results"], b"")
                self.assertEqual(run.call_args.args[0][-2:], ["--resume", str(attempt)])
            (attempt / "reservation.json").write_text(json.dumps(
                {"state": "failed", "allocation": "released", "slurm": {"state": "NODE_FAIL", "exit_code": 1}},
            ))
            with patch.object(post_build.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
                with self.assertRaisesRegex(ValueError, "outcome is unavailable"):
                    post_build.h20_result(args, root / "groups", root)


if __name__ == "__main__":
    unittest.main()
