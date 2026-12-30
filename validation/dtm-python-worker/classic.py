#!/usr/bin/env python3
"""Exercise the Classic site-driver contract on isolated worker copies."""
import errno
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
UNIT = "Regression/plain-unit"
TASK = "5"


def tool(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env python3\nimport os, sys\nfrom pathlib import Path\n" + body)
    path.chmod(0o755)


class ClassicDriver(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="classic worker [test] ")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.scripts = self.root / "Scripts"
        self.unit = self.root / "groups" / UNIT
        (self.unit / "Src").mkdir(parents=True)
        (self.unit.parent / "tmconfig").write_text('UNIT_DRIVER="site worker.py"\n')
        self.saved = self.root / "saved [1]"
        self.saved.mkdir()
        self.msgs = self.saved / "TMmsgs"
        self.result = self.msgs / f"result.{TASK}"
        self.tools = self.scripts / "utils"
        self.driver = self.scripts / "drivers/site worker.py"
        self.meta = self.scripts / "drivers/meta-driver.py"
        tool(self.driver, """
flag, unit = sys.argv[1:]
assert flag == '-unit' and unit == 'Regression/plain-unit'
assert Path(os.environ['UNITSRCPATH']).is_dir()
if os.environ.get('CTI_ENUMFILE'):
    with open(os.environ['CTI_ENUMFILE'], 'a') as f:
        f.write(unit + '/case.c\\n')
    sys.exit()
work = Path(os.environ['TEST_WORK_DIR']) / unit
(work/'captured').write_text('evidence')
(work/'.linked').symlink_to('captured')
(work/'worker').write_text(os.environ['TEST_WORK_DIR'])
(work/'replay').write_text('#!/bin/sh\\ncat .linked\\n')
(work/'replay').chmod(0o750)
Path(os.environ['CTI_MSGS_FILE']).write_text(unit + '/case.c DiffPgmOut\\n')
""")
        shutil.copy2(ROOT / "Scripts/drivers/meta-driver.py", self.meta)
        self.env = dict(PATH=os.environ["PATH"], CTI_GROUPS=str(self.root / "groups"), CTI_HOME=str(self.root),
                        DTM_WORKDIR=str(self.root / "worker scratch"), TEST_WORK_DIR=str(self.saved))

    def invoke(self, expected=0, unit=UNIT, **env):
        command = [sys.executable, "-B", self.meta, "-unit", unit, "-uid", TASK]
        result = subprocess.run(command, cwd=self.root, env={**self.env, **env}, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(expected, result.returncode, result.stderr)
        return result.stderr

    def test_enumeration_and_real_workspace(self):
        self.invoke(CTI_ENUMFILE="enumfile", PRE_RUN_HOOKS="missing")
        self.assertEqual((self.msgs / "enumfile.5").read_text(), UNIT + "/case.c\n")
        self.assertFalse(self.result.exists())
        self.invoke(DTM_USE_REAL_WORKDIR="yes")
        self.assertEqual((self.saved / UNIT / "worker").read_text(), str(self.saved))
        self.assertEqual(self.result.read_text(), UNIT + "/case.c DiffPgmOut\n")
        self.invoke(expected=3, DTM_USE_REAL_WORKDIR="true")
        self.assertEqual((self.saved / UNIT / "captured").read_text(), "evidence")

    def test_empty_enumeration(self):
        tool(self.driver, "sys.exit(0)\n")
        self.invoke(CTI_ENUMFILE="yes")
        self.assertEqual((self.msgs / "enumfile.5").read_bytes(), b"")

    def hook(self, name, code):
        tool(self.tools / name, """
unit, work, log = sys.argv[1:]
assert unit == "Regression/plain-unit" and Path(work) == Path(os.environ["TEST_WORK_DIR"]) / unit
assert Path(log).parent == Path(os.environ["TEST_WORK_DIR"]) / "TMmsgs"
with open(log, 'a') as output:
    print(Path(sys.argv[0]).name, file=output)
""" + f"sys.exit({code})\n")

    def test_pre_hook_blocks_and_later_hooks_run(self):
        self.hook("first", 142)
        self.hook("last", 0)
        (self.unit / "tmconfig").write_text("PRE_RUN_HOOKS=override-me\n")
        err = self.invoke(Regression_plain_unit_PRE_RUN_HOOKS="first", EXTRA_POST_PRE_RUN_HOOKS="last")
        self.assertIn("exited with status 142", err)
        self.assertEqual((self.msgs / "run.5.Pre").read_text(), "first\nlast\n")
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} PreRunHookError\n")
        self.assertFalse((self.saved / UNIT / "captured").exists())

    def test_post_hook_advisory_scratch_and_replay(self):
        self.hook("post", 143)
        err = self.invoke(POST_RUN_HOOKS="missing post")
        self.assertIn("cannot access or execute", err)
        self.assertIn("exited with status 143", (self.msgs / "result.5.Warnings").read_text())
        self.assertEqual((self.msgs / "run.5.Post").read_text(), "post\n")
        self.assertEqual(self.result.read_text(), UNIT + "/case.c DiffPgmOut\n")
        original = self.saved / UNIT
        self.assertFalse(Path((original / "worker").read_text()).exists())
        copied = self.root / "private replay"
        shutil.copytree(original, copied, symlinks=True)
        self.assertTrue((copied / ".linked").is_symlink())
        self.assertEqual(subprocess.check_output(["./replay"], cwd=copied), b"evidence")
        (copied / "captured").write_text("changed")
        self.assertEqual((original / ".linked").read_text(), "evidence")

    def test_stock_driver_alias_uses_only_python(self):
        (self.unit / "tmconfig").write_text("UNIT_DRIVER=regression.pl\n")
        self.driver.rename(self.driver.with_name("regression.py"))
        tool(self.driver.with_name("regression.pl"), "raise RuntimeError('must not run')\n")
        self.invoke()
        self.assertEqual(self.result.read_text(), UNIT + "/case.c DiffPgmOut\n")

    def test_unknown_driver_and_dynamic_config(self):
        (self.unit / "tmconfig").write_text("UNIT_DRIVER=old.pl\n")
        tool(self.driver.with_name("old.pl"), "raise RuntimeError()\n")
        self.assertIn("Unsupported legacy entry", self.invoke(expected=17))
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} DriverInternalError\n")
        (self.unit / "tmconfig").write_text("UNIT_DRIVER=$(touch escaped)\n")
        other = self.root / "different"
        other.mkdir()
        self.assertIn("literal", self.invoke(expected=17, TEST_WORK_DIR=str(other)))
        self.assertFalse((other / "escaped").exists() or (self.root / "escaped").exists())

    def test_linked_destinations_and_task_traversal(self):
        sentinel = self.root / "outside"
        sentinel.write_text("untouched")
        self.msgs.mkdir()
        self.result.symlink_to(sentinel)
        self.invoke(expected=3)
        self.result.unlink()
        (self.saved / "Regression").symlink_to(self.root)
        self.invoke(expected=3)
        self.invoke(expected=3, unit="../escape")
        self.assertEqual(sentinel.read_text(), "untouched")
        self.assertFalse((self.root / "plain-unit").exists())

    def test_collection_error_retains_scratch_and_prior_files(self):
        tool(self.driver, """
saved = Path(os.environ["SAVED_TEST_WORK_DIR"])
unit = sys.argv[2]
(Path(os.environ["TEST_WORK_DIR"]) / unit / "case.out").write_text("new")
(saved / unit / "case.out").write_text("earlier")
Path(os.environ["CTI_MSGS_FILE"]).write_text(unit + "/case.c SuccessExec\\n")
""")
        err = self.invoke(expected=17)
        self.assertIn("retained worker scratch", err)
        scratch, = (self.root / "worker scratch").glob("tm.work.*")
        self.assertEqual((scratch / UNIT / "case.out").read_text(), "new")
        self.assertEqual((self.saved / UNIT / "case.out").read_text(), "earlier")
        self.assertEqual((scratch / "TMmsgs/result.5").read_text(), UNIT + "/case.c SuccessExec\n")
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} CopyFailUnknown\n")

    def test_storage_pressure_records_terminal_copy_failure(self):
        execute = runpy.run_path(str(self.meta))["execute"]
        with patch("os.link", side_effect=OSError(errno.ENOSPC, "fixture disk full")):
            self.assertEqual(execute(UNIT, TASK, self.env.copy()), 17)
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} CopyFailNoDisk\n")
        scratch, = (self.root / "worker scratch").glob("tm.work.*")
        self.assertEqual((scratch / UNIT / "captured").read_text(), "evidence")

    def test_scratch_cannot_inject_other_task_results(self):
        tool(self.driver, """
here = Path(os.environ["CTI_MSGS_FILE"]).parent
(here / "result.6").write_text("invalid")
(Path(os.environ["TEST_WORK_DIR"]) / sys.argv[2] / "evidence").write_text("kept")
""")
        self.assertIn("Unexpected scratch message", self.invoke(expected=17))
        self.assertFalse((self.msgs / "result.6").exists())
        self.assertEqual((self.saved / UNIT / "evidence").read_text(), "kept")
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} CopyFailUnknown\n")

    def test_queued_cancellation(self):
        self.msgs.mkdir()
        (self.msgs / "dtm_cancel.5").write_text(UNIT + "\n")
        self.invoke()
        self.assertFalse(self.result.exists() or (self.saved / UNIT).exists())

    def test_running_cancellation_collects_partial_output(self):
        tool(self.driver, """
import time
unit = sys.argv[2]
(Path(os.environ["TEST_WORK_DIR"]) / unit / "case.out").write_text("partial")
(Path(os.environ["SAVED_TEST_WORK_DIR"]) / "ready").touch()
time.sleep(20)
""")
        command = [sys.executable, "-B", self.meta, "-unit", UNIT, "-uid", TASK]
        with subprocess.Popen(command, cwd=self.root, env=self.env, stderr=subprocess.PIPE,
                              start_new_session=True) as process:
            try:
                for _ in range(100):
                    if (self.saved / "ready").exists():
                        break
                    time.sleep(.05)
                self.assertTrue((self.saved / "ready").exists())
                (self.msgs / "dtm_cancel.5").write_text(UNIT + "\n")
                os.killpg(process.pid, signal.SIGTERM)
                self.assertEqual(process.wait(timeout=3), 5)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
        self.assertEqual((self.saved / UNIT / "case.out").read_text(), "partial")
        self.assertFalse(self.result.exists())

    def test_driver_error_and_diagnosed_exit(self):
        tool(self.driver, "sys.exit(1)\n")
        self.assertIn("returned 1", self.invoke(expected=17))
        self.assertEqual(self.result.read_text(), f"UNIT {UNIT} DriverInternalError\n")
        other = self.root / "rerun"
        other.mkdir()
        tool(self.driver, """
Path(os.environ["CTI_MSGS_FILE"]).write_text("UNIT " + sys.argv[2] + " ScriptInternalError\\n")
sys.exit(17)
""")
        self.hook("advisory", 0)
        self.invoke(expected=17, TEST_WORK_DIR=str(other), POST_RUN_HOOKS="advisory")
        self.assertEqual((other / "TMmsgs/run.5.Post").read_text(), "advisory\n")
        self.assertEqual((other / "TMmsgs/result.5").read_text(), f"UNIT {UNIT} ScriptInternalError\n")


if __name__ == "__main__":
    unittest.main()
