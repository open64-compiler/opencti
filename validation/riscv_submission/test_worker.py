"""Worker lifecycle tests with compilation and process launch mocked."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch
from cti.riscv_worker import gateway, execute, profile_tools
from cti.riscv_recipes import SCHEMA, profile_id, recipe, reference
from cti.store import atomic_write
from cti.store import sha256
from cti.records import canonical


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.config = {"spool": str(self.root / "spool"), "recipes": str(self.root / "recipes.json")}
        self.source = self.root / "suite"
        self.source.mkdir()
        (self.source / "a.c").write_bytes(b"int a;")
        case = {"source": "a.c", "coverage": "compile", "march": "rv64gc", "abi": "lp64d",
                "optimization": "-O0", "frontend_options": []}
        self.spec = {"test": "Regression/riscv/a.case", "original_attempt": "1" * 64,
                     "source_sha256": sha256(b"int a;"), "profile": profile_id(case), "case": case}
        self.changed = {**self.spec, "test": "changed", "source_sha256": sha256(b"old")}
        atomic_write(Path(self.config["recipes"]),
                     canonical({"schema": SCHEMA, "recipes": [recipe(self.spec), recipe(self.changed)]}), mode=0o600)
        self.job = {"id": "b" * 32, "worker_provenance": {"fixture": True}, "cases": [reference(self.spec)]}

    def test_submit_rejects_client_supplied_command_fields_before_creating_a_job(self):
        selection = {**self.job["cases"][0], "argv": ["unexpected"]}
        with patch("cti.riscv_worker.subprocess.Popen") as launch, self.assertRaisesRegex(
                ValueError, "Select a registered test"):
            gateway(self.root / "config", self.config, {"action": "submit", "job": {**self.job, "cases": [selection]}})
        launch.assert_not_called()
        self.assertFalse(Path(self.config["spool"]).exists())

    def test_legacy_descriptors_are_usable_only_when_approved(self):
        directory = self.root / "job"
        directory.mkdir()
        altered = {**self.spec, "case": {**self.spec["case"], "frontend_options": ["-DNEW=1"]}}
        (directory / "request.json").write_bytes(canonical({**self.job, "cases": [altered]}))
        with patch("cti.riscv_worker.runner_for") as load:
            execute(self.config, directory)
        load.assert_not_called()
        result = json.loads((directory / "response.json").read_bytes())
        self.assertEqual(result["state"], "preflight_failed")
        self.assertIn("not approved", result["message"])
        (directory / "request.json").write_bytes(canonical({**self.job, "cases": [self.spec]}))
        with patch("cti.riscv_worker.runner_for") as load, patch(
                "cti.riscv_worker.profile_tools", return_value={"different": True}):
            execute(self.config, directory)
        load.assert_called_once()
        self.assertIn("Worker tools changed", json.loads((directory / "response.json").read_bytes())["message"])

    def test_registry_changed_after_submission_stops_before_loading_runner(self):
        directory = self.root / "job"
        directory.mkdir()
        (directory / "request.json").write_bytes(canonical(self.job))
        atomic_write(Path(self.config["recipes"]),
                     canonical({"schema": SCHEMA, "recipes": [recipe(self.changed)]}), mode=0o600)
        with patch("cti.riscv_worker.runner_for") as load:
            execute(self.config, directory)
        load.assert_not_called()
        self.assertFalse((directory / "execution.json").exists())
        self.assertEqual(json.loads((directory / "response.json").read_bytes())["state"], "preflight_failed")

    def test_duplicate_gateway_request_starts_only_one_remote_process(self):
        with patch('cti.riscv_worker.subprocess.Popen',return_value=SimpleNamespace(pid=123)) as launch, patch('cti.riscv_worker.os.kill'):
            a=gateway(self.root/'config',self.config,{'action':'submit','job':self.job})
            b=gateway(self.root/'config',self.config,{'action':'submit','job':self.job})
        self.assertEqual((a['state'],b['state']),('preflighting','preflighting'));launch.assert_called_once()
        changed={**self.job,'cases':[]}
        with self.assertRaises(ValueError):gateway(self.root/'config',self.config,{'action':'submit','job':changed})
    def test_collection_retains_original_source_and_digest_bound_output(self):
        directory=self.root/'job';directory.mkdir();(directory/'request.json').write_bytes(canonical(self.job))
        def compile(case,work):
            (work/'assembly.log').write_text('fixture only')
            return 'pass','unsupported'
        runner=SimpleNamespace(TESTSUITE=self.source,compile_source=compile)
        with patch('cti.riscv_worker.runner_for', return_value=runner), patch('cti.riscv_worker.profile_tools', return_value={'fixture':True}):
            execute(self.config, directory)
        result=json.loads((directory/'response.json').read_bytes())
        self.assertEqual(result['state'],'completed')
        self.assertEqual(result['request_sha256'],sha256(canonical(self.job)))
        self.assertEqual((self.source/'a.c').read_bytes(),b'int a;')
        self.assertTrue((directory/'case-0/assembly.log').is_file())
    def test_changed_source_never_executes(self):
        directory=self.root/'job';directory.mkdir();(directory/'request.json').write_bytes(canonical(self.job))
        (self.source/'a.c').write_bytes(b'changed')
        runner=SimpleNamespace(TESTSUITE=self.source,compile_source=lambda *_:self.fail('must not execute'))
        with patch('cti.riscv_worker.runner_for', return_value=runner), patch('cti.riscv_worker.profile_tools', return_value={'fixture':True}):
            execute(self.config, directory)
        self.assertEqual(json.loads((directory/'response.json').read_bytes())['state'],'preflight_failed')

    def test_post_submission_tool_drift_stops_before_snapshot_or_compile(self):
        directory = self.root / "job"
        directory.mkdir()
        (directory / "request.json").write_bytes(canonical(self.job))
        runner = SimpleNamespace(compile_source=lambda *_: self.fail("must not execute"))
        with patch("cti.riscv_worker.runner_for", return_value=runner), patch(
                "cti.riscv_worker.profile_tools", return_value={"different": True}):
            execute(self.config, directory)
        response = json.loads((directory / "response.json").read_bytes())
        self.assertEqual(response["state"], "preflight_failed")
        self.assertEqual(response["observed_provenance"], {"different": True})
        self.assertFalse((directory / "execution.json").exists())

    def test_frontend_profile_does_not_require_backend_tools(self):
        runner = self.root / "runner.py"
        runner.write_text("# fixture")
        for name in ("frontend", "ir_b2a"):
            executable = self.root / name
            executable.write_text("fixture executable bytes")
            executable.chmod(0o700)
        sysroot = self.root / "sysroot"
        (sysroot / "usr/include").mkdir(parents=True)
        resource = self.root / "resource"
        (resource / "include").mkdir(parents=True)
        environment = {"OPEN64_RV64_CLANG_FRONTEND": str(self.root / "frontend"),
                       "OPEN64_RV64_IR_TOOLS": str(self.root),
                       "OPEN64_RV64_SYSROOT": str(sysroot),
                       "OPEN64_CLANG_RESOURCE_DIR": str(resource)}
        with patch.dict("os.environ", environment, clear=True):
            metadata = profile_tools({"runner": str(runner)}, SimpleNamespace(),
                                     ["frontend-whirl", "rv64gc_zihintntl", "lp64", "-O0"])
            self.assertEqual(set(metadata["tools"]), {"frontend", "ir_b2a"})
            with self.assertRaisesRegex(ValueError, "executable unavailable: driver"):
                profile_tools({"runner": str(runner)}, SimpleNamespace(),
                              ["compile", "rv64gc", "lp64d", "-O0"])

    def test_probe_distinguishes_connection_profile_and_source(self):
        runner = SimpleNamespace(TESTSUITE=self.source)
        request = {"action": "probe", "profile": ["compile", "rv64gc", "lp64d", "-O0"],
                   "cases": self.job["cases"] + [reference(self.changed)]}
        with patch("cti.riscv_worker.runner_for", return_value=runner), patch(
                "cti.riscv_worker.profile_tools", side_effect=ValueError("Required compiler unavailable")):
            result = gateway(self.root / "config", self.config, request)
        self.assertEqual(result["connection"]["state"], "connected")
        self.assertEqual(result["profile"]["state"], "blocked")
        with patch("cti.riscv_worker.runner_for", return_value=runner), patch(
                "cti.riscv_worker.profile_tools", return_value={"fixture": True}):
            result = gateway(self.root / "config", self.config, request)
        self.assertEqual(result["cases"][self.job["cases"][0]["test"]]["state"], "eligible")
        self.assertEqual(result["cases"]["changed"]["code"], "source_mismatch")

if __name__=='__main__':unittest.main()
