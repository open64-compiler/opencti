"""Check tutorial verdicts against a private results store without Docker."""

from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import uuid

import check
import dashboard
from cti.ingest import row
from cti.native_catalog import CAMPAIGN
from cti.records import StoreError, identity
from cti.test_launcher import TICKET


class CompletionTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.lab = check.Lab(Path(directory.name))
        self.lab.store = check.Store.create(self.lab.root / "results")
        self.lab.store.commit("suite", [
            row("campaign", [CAMPAIGN], {}),
            row("test", [CAMPAIGN, check.GSL], {}),
        ])

    def record(self, state, totals, *, failure=False, error=None):
        key = f"web-{uuid.uuid4().hex}-1"
        run = [CAMPAIGN, key]
        attempt = [*run, check.GSL, "original"]
        records = [
            row("run", run, {"label": key, "state": state, "totals": totals}),
            row("attempt", attempt, {"status": "failed" if failure else "passed",
                                     "raw_tag": "DiffPgmOut" if failure else "SuccessExec"}),
        ]
        if error:
            records.append(row("annotation", [TICKET + "error:" + key], {"message": error}))
        self.lab.store.commit(key, records)
        return {"run_id": identity("run", run), "run_key": key, "attempt": identity("attempt", attempt)}

    def test_terminal_attempt_cannot_hide_launcher_error(self):
        run = self.record("running", None, error="stopped after collection")
        self.lab.browser = Mock(return_value=run)
        plan = {"tests": [{"id": check.GSL}], "git_source": {"review": "review"}, "image_id": "image"}
        with self.assertRaisesRegex(AssertionError, "Launcher error .*stopped after collection"):
            self.lab.run(plan, ["compile", "run"])

    def test_cli_verdict_cannot_replace_persisted_completion(self):
        run = self.record("running", None)
        attempt = {"id": run["attempt"], "test": check.GSL}
        result = {"state": "completed", "totals": [1, 1, 0],
                  "attempts": [dict(attempt, status="passed", tag="SuccessExec")]}
        with patch.object(check, "prepare", return_value=dict(run, attempts=[attempt])), \
                patch.object(check, "execute", return_value=result), self.assertRaisesRegex(AssertionError, "running"):
            self.lab.run({"id": "plan", "tests": [{"id": check.GSL}]}, ["compile", "run"])

    def test_exact_run_state_totals_and_error(self):
        passing = self.record("completed", [1, 1, 0])
        failed = self.record("completed", [1, 0, 1], failure=True)
        unfinished = self.record("running", [1, 1, 0])
        missing = self.record("completed", None)
        broken = self.record("completed", [1, 1, 0], error="launcher crashed")
        catalog = check.Catalog(self.lab.store)
        check.check_completion(catalog, passing, "passed")
        check.check_completion(catalog, failed, "failed")
        for run, status in ((passing, "failed"), (failed, "passed"), (unfinished, "passed"),
                            (missing, "passed"), (broken, "passed")):
            with self.subTest(run=run, status=status), self.assertRaises(AssertionError):
                check.check_completion(catalog, run, status)

    def test_restart_detects_changed_evidence_before_scheduled_run(self):
        self.lab.dashboard = True
        first = self.record("completed", [1, 1, 0])["attempt"]
        catalog = check.Catalog(self.lab.store)
        catalog.manifests[first] = {"entries": [{"path": "observation.json", "sha256": "a" * 64}]}
        catalog.portable[first] = ((), {}, {"inputs.tar": "b" * 64})

        @contextmanager
        def session(lab):
            yield Mock()
            # Change only the in-memory fixture as the first dashboard closes.
            catalog.manifests[first]["entries"][0]["sha256"] = "c" * 64

        rerun = Mock(side_effect=AssertionError("Scheduled run reached with changed evidence"))
        with patch.object(self.lab, "setup"), \
                patch.multiple(dashboard, site_start=Mock(), browser_session=session,
                               schedule_options=Mock(return_value={})), \
                patch.multiple(check, regressions=Mock(), lno=Mock(return_value=({}, first)),
                               Catalog=Mock(return_value=catalog), run_lno=rerun):
            with self.assertRaisesRegex(AssertionError, "changed during dashboard restart"):
                check.run_examples(self.lab)
        rerun.assert_not_called()

    def test_failure_restart_rejects_new_run_before_replay(self):
        failed = self.record("completed", [1, 0, 1], failure=True)
        saved = self.lab.store.records()

        @contextmanager
        def restart(lab, *, replay_only):
            self.assertTrue(replay_only)
            self.record("completed", [1, 1, 0])
            yield Mock()

        with patch.object(dashboard, "browser_session", restart), patch.object(check, "replay") as replay:
            with self.assertRaisesRegex(AssertionError, "changed before reopening the failure"):
                check.reopen_failure(self.lab, (failed["attempt"], "revision", b"diff"), saved, "old")
        replay.assert_not_called()

    def test_failure_restart_rejects_reused_replay_session(self):
        failed = self.record("completed", [1, 0, 1], failure=True)
        failure = (failed["attempt"], "revision", b"diff")
        browser = Mock()
        with patch.object(dashboard, "browser_session", return_value=nullcontext(browser)), \
                patch.object(check, "replay", return_value="old") as replay:
            with self.assertRaisesRegex(AssertionError, "reused the earlier replay session"):
                check.reopen_failure(self.lab, failure, self.lab.store.records(), "old")
        replay.assert_called_once_with(self.lab.store, *failure, browser=browser, reopen=True)

    def test_retry_requires_confirmed_cleanup_of_only_the_interrupted_session(self):
        failed = self.record("completed", [1, 0, 1], failure=True)
        failure = (failed["attempt"], "revision", b"diff")
        records = self.lab.store.records()
        registry = self.lab.store.root / "debug-sessions"
        previous = uuid.uuid4().hex
        workspace = registry / previous
        workspace.mkdir(parents=True)
        with patch.object(check, "release_resources", return_value=False) as cleanup, \
                patch.object(check, "reopen_failure") as reopen:
            with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                check.retry_interrupted_replay(self.lab, failure, records, previous)
            cleanup.return_value = True
            with self.assertRaisesRegex(AssertionError, "workspace still present"):
                check.retry_interrupted_replay(self.lab, failure, records, previous)
            other = registry / uuid.uuid4().hex
            other.mkdir()
            cleanup.reset_mock()
            with self.assertRaisesRegex(RuntimeError, "Unexpected session"):
                check.retry_interrupted_replay(self.lab, failure, records, previous)
            cleanup.assert_not_called()
            reopen.assert_not_called()
            self.assertTrue(other.is_dir())

    def test_retry_rechecks_saved_bytes_after_cleanup(self):
        failed = self.record("completed", [1, 0, 1], failure=True)
        failure = (failed["attempt"], "revision", b"diff")
        answer = b"original baseline"
        digest = check.sha256(answer)
        self.lab.store.commit("baseline", [row("baseline", ["answer"], {"sha256": digest}, [digest])],
                              {digest: answer})
        saved = self.lab.store.records()

        def corrupt_copy(store):
            # Keep the saved metadata intact but replace the private fixture's bytes.
            path = store.object_file(digest)
            path.unlink()
            path.write_bytes(b"changed baseline")
            return True

        with patch.object(check, "release_resources", corrupt_copy), patch.object(check, "reopen_failure") as reopen:
            with self.assertRaisesRegex(StoreError, "digest mismatch"):
                check.retry_interrupted_replay(self.lab, failure, saved, uuid.uuid4().hex)
        reopen.assert_not_called()

    def test_schedule_review_cannot_submit_before_confirmation(self):
        def enqueue(action, **_):
            self.assertEqual(action, "start")
            self.lab.store.commit("unexpected", [row("annotation", [TICKET + "a" * 32], {})])

        self.lab.browser = enqueue
        plan = {"id": "lno", "tests": [{"id": "Regression/lno/bug15841.c"}]}
        with self.assertRaisesRegex(AssertionError, "Reviewing a schedule"):
            self.lab.run(plan, ["compile"], scheduled=True)

    def test_schedule_rejects_reused_or_duplicate_tickets_and_default_preset(self):
        case = "Regression/lno/bug15841.c"
        preset = "Classic schedule · lno"
        receipt = {"submission": "b" * 32, "run_id": "scheduled-run"}
        job = {"run_id": receipt["run_id"], "tests": [case]}
        plan = {"launch_settings": {"options": {"Preset": preset}}}

        def ticket(letter):
            return row("annotation", [TICKET + letter * 32], {"jobs": [job], "selection": {"preset": preset}})

        before = [ticket("a")]
        after = before + [ticket("b")]
        check.check_scheduled_submission(before, after, receipt, case, plan)
        for records, result in ((before, dict(receipt, submission="a" * 32)), (after + [ticket("c")], receipt)):
            with self.assertRaisesRegex(AssertionError, "one new schedule submission"):
                check.check_scheduled_submission(before, records, result, case, plan)
        plan["launch_settings"]["options"]["Preset"] = "Default"
        with self.assertRaises(AssertionError):
            check.check_scheduled_submission(before, after, receipt, case, plan)


if __name__ == "__main__":
    unittest.main()
