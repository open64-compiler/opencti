"""Exercise the worker boundary without Docker, a site, or an open Java port."""
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.dtm_worker import Worker, run_assignment, stage_group
from cti.native_catalog import NATIVE_OPTIONS, PLAN, pin_plan, retained_plan
from cti.store import Store, canonical, sha256


class Dispatch(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.store = Store.create(self.root / "submitter")
        self.work = self.root / "dispatch"
        units = [f"Regression/unit{n}" for n in range(1, 12)]
        self.tests = [{"id": f"{unit}/case.c", "unit": unit, "options": {"CC": {"value": "cc"}}}
                      for unit in units]
        packet = b"placeholder, never executed"
        plan = {"schema": PLAN, "inputs_sha256": sha256(packet), "units": units + ["Regression/empty"],
                "tests": self.tests, "options_reader": NATIVE_OPTIONS}
        self.plan = pin_plan(self.store, packet, plan)["id"]
        self.group = stage_group(self.store, self.plan, "5", self.work)
        self.directory = self.work / "units/10"
        self.state = Store(self.directory / "state")
        self.meta = self.group["tasks"]["10"]
        self.messages = self.work / "TMmsgs"
        self.receipt = self.directory / "receipt.json"

    def dispatch(self):
        return run_assignment(self.work, "5", "10", "Regression/unit10", Event(), StringIO())

    def test_selection_and_publication_recovery(self):
        self.assertEqual(len(self.group["tasks"]), 11)
        self.assertEqual((self.work / "TMUnits").read_text().splitlines()[9], "10  Regression/unit10")
        plan = retained_plan(self.state, self.meta["plan_id"])
        self.assertEqual(plan["tests"], [self.tests[9]])
        self.assertEqual(plan["units"], ["Regression/unit10"])
        self.assertEqual(len(retained_plan(self.store, self.plan)["tests"]), 11)
        with self.assertRaises(FileExistsError):
            stage_group(self.store, self.plan, "6", self.work)
        attempts = [{"status": "failed", "tag": "CompileErr", "test": self.tests[9]["id"]}]
        with patch.object(Worker, "monitor", return_value={"attempts": attempts}) as run:
            self.assertEqual(self.dispatch(), 0)
            snapshot = self.receipt.read_bytes()
            result = self.messages / "result.10"
            self.assertEqual(result.read_text(), "Regression/unit10/case.c CompileErr\n")
            self.receipt.unlink()
            result.unlink()
            self.assertEqual(self.dispatch(), 0)
            self.assertEqual(self.receipt.read_bytes(), snapshot)
            result.write_text("previous result\n")
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                self.dispatch()
            self.assertEqual(result.read_text(), "previous result\n")
            run.assert_called_once()

    def test_assignment_binding(self):
        manifest = self.work / "dtm-group.json"
        altered = json.loads(manifest.read_bytes())
        altered["tasks"]["10"]["run_key"] = "different"
        manifest.write_bytes(canonical(altered))
        with self.assertRaisesRegex(ValueError, "pinned dTM assignment"):
            self.dispatch()
        self.assertFalse(self.receipt.exists())

    def test_wrong_run_key_binding(self):
        worker = Worker(self.state, self.meta["plan_id"], self.meta["run_key"])
        worker.prepare()
        with self.assertRaisesRegex(ValueError, "another plan"):
            Worker(self.state, self.plan, self.meta["run_key"]).run()
        self.assertTrue(self.state.records())

    def test_reject_linked_enumeration(self):
        enum = self.messages / "enumfile.10"
        saved = self.root / "saved"
        enum.rename(saved)
        enum.symlink_to(saved)
        with self.assertRaises((OSError, ValueError)):
            self.dispatch()
        self.assertEqual(saved.read_text(), "Regression/unit10/case.c\n")
        self.assertFalse(self.receipt.exists())

    def test_failed_launch_preserves_previous_log(self):
        previous = self.root / "earlier"
        previous.write_text("retain")
        (self.work / "runUTM.out.10").symlink_to(previous)
        for _ in range(2):
            command = [ROOT / "dtm/bin/dtm_runUTM.py", "-id=6:10:Regression/unit10", f"-w={self.work}"]
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 3)
            self.assertRegex(result.stdout, r"^PID [0-9]+\n[^\n]+\n%%RTN%% 3\n$")
        self.assertEqual(len(list(self.work.glob("runUTM.out.10.retry-*"))), 2)
        self.assertEqual(previous.read_text(), "retain")


if __name__ == "__main__":
    unittest.main()
