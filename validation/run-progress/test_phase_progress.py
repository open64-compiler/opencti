"""Check live progress validation and collection precedence."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cti.native_progress import present_progress, worker_events


class PhaseProgressTests(unittest.TestCase):
    def test_only_a_monotonic_prefix_of_the_pinned_recipe_is_accepted(self):
        started = {"phase": "compile", "state": "running"}
        passed = {"phase": "compile", "state": "continue"}
        running = {"phase": "run", "state": "running"}
        names = ["compile", "run", "compare"]
        previous = [started, passed]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"

            def read(events, digest="recipe"):
                path.write_text(json.dumps({"recipe_sha256": digest, "events": events}))
                return worker_events(path, "recipe", names, previous)

            self.assertEqual(read([*previous, running]), [*previous, running])
            self.assertEqual(read(previous), previous)
            self.assertEqual(read([started]), previous)
            self.assertEqual(read([*previous, running], "different recipe"), previous)
            self.assertEqual(read([*previous, {"phase": "compare", "state": "running"}]), previous)
            self.assertEqual(read([started, {"phase": "compile", "state": "failed"}, running]), previous)
            self.assertEqual(read([*previous, {"phase": "run", "state": ["running"]}]), previous)
            self.assertEqual(read([*previous, {**running, "argv": ["unexpected"]}]), previous)
            path.write_bytes(b"[" * 65_536)
            self.assertEqual(worker_events(path, "recipe", names, previous), previous)
            path.unlink()
            self.assertEqual(worker_events(path, "recipe", names, previous), previous)

    def test_collected_phase_overrides_live_progress_and_unfinished_phases_are_explicit(self):
        saved = {"phases": ["compile", "run", "compare"], "events": [
            {"phase": "compile", "state": "running"},
            {"phase": "compile", "state": "continue"},
            {"phase": "run", "state": "running"},
        ]}
        self.assertEqual(present_progress(saved, [], status="running"), [
            {"phase": "compile", "state": "passed"},
            {"phase": "run", "state": "running"},
            {"phase": "compare", "state": "queued"},
        ])
        self.assertEqual(present_progress(saved, [{"phase": "compile", "outcome": "failed"}], status="failed"), [
            {"phase": "compile", "state": "failed"},
            {"phase": "run", "state": "interrupted"},
            {"phase": "compare", "state": "not_run"},
        ])
        self.assertEqual(present_progress(saved, [{"phase": "compile", "outcome": "continue"}], status="incomplete")[-1],
                         {"phase": "compare", "state": "unobserved"})
        self.assertEqual(present_progress(None, [{"phase": "compile", "outcome": "continue"}], status="failed"),
                         [{"phase": "compile", "state": "passed"}])

    def test_historical_phase_without_outcome_remains_visible(self):
        self.assertEqual(present_progress(None, [{"phase": "compile", "diagnostic_signal": "SIGSEGV"}], status="failed"),
                         [{"phase": "compile", "state": "unknown"}])
