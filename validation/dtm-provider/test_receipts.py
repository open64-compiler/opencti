"""Exercise the dTM admission and reconnect boundaries without a Java process."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti.dtm_files import read, write
from cti.dtm_provider import DtmQueue
from cti.dtm_scheduler import observe

GENERATION = "a" * 32
NEW_GENERATION = "b" * 32
TICKET = "c" * 32
RUN = "d" * 64


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.job = self.root / ("job-" + TICKET)
        self.job.mkdir(mode=0o700)
        self.spool = self.root / "spool"
        self.spool.mkdir(mode=0o700)
        self.request = {"run_id": RUN}
        write(self.job / "request.json", self.request)

    def test_lost_submission_does_not_open_another_java_group(self):
        with patch("cti.dtm_scheduler.pilot.submit", side_effect=OSError("disconnected")) as submit:
            with self.assertRaises(OSError):
                observe(self.job, self.spool, GENERATION)
            observe(self.job, self.spool, GENERATION)
            observe(self.job, self.spool, NEW_GENERATION)
            submit.assert_called_once()
        status = read(self.job / "status.json")
        self.assertEqual(status["state"], "unknown")
        self.assertEqual(status["generation"], GENERATION)

    def test_replacement_scheduler_keeps_unknown_ticket_and_can_observe_local_completion(self):
        with patch("cti.dtm_scheduler.pilot.submit", return_value={"state": "queued", "task": "3:1:Regression/NativePilot"}) as submit:
            observe(self.job, self.spool, GENERATION)
            observe(self.job, self.spool, NEW_GENERATION)
            submit.assert_called_once()
        self.assertEqual(read(self.job / "status.json")["state"], "unknown")
        self.assertEqual(read(self.job / "status.json")["task"], "3:1:Regression/NativePilot")
        write(self.job / "done.json", self.request)
        observe(self.job, self.spool, NEW_GENERATION)
        self.assertEqual(read(self.job / "status.json")["state"], "done")

    def test_withdrawn_ticket_never_opens_java_group(self):
        write(self.job / "cancel", True)
        with patch("cti.dtm_scheduler.pilot.submit") as submit:
            observe(self.job, self.spool, GENERATION)
            observe(self.job, self.spool, NEW_GENERATION)
        submit.assert_not_called()
        self.assertEqual(read(self.job / "status.json")["state"], "cancelled")

    def test_dashboard_reports_stale_scheduler_without_changing_completed_run(self):
        queue = DtmQueue(None, self.root)
        with patch.object(queue, "observation", return_value={
                "generation": GENERATION, "state": "assigned", "task": "3:1:Regression/NativePilot"}):
            job = {"run_id": RUN}
            self.assertEqual(queue.status(job, "running")["state"], "unknown")
            self.assertEqual(queue.status(job, "completed")["state"], "completed")
            write(self.root / "scheduler.json", {"generation": GENERATION, "slots": 2})
            self.assertEqual(queue.status(job, "running")["state"], "running")


if __name__ == "__main__":
    unittest.main()
