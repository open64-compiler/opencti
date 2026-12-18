"""Exercise Classic summary verification on disposable copies of the Friday evidence."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cti.classic_annotations import Context
from cti.classic_schedules import iter_summary_failures, summary_failures
from lib.classic_annotation_logs import ClassicContext, log_revision
from lib.classic_data import read_schedule, schedule_payload
from lib.classic_exports import failure_snapshot

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "validation/phase0/reference/evidence/reference-001/worker"


class AnnotationLogTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("reference.sched", "cache/errors.fri.cache", "alpha/fri/summary.log", "beta/fri/summary.log"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((SOURCE / name).read_bytes().replace(b"/export", os.fsencode(self.root)))
        self.alpha = self.root / "alpha/fri/summary.log"
        self.beta = self.root / "beta/fri/summary.log"
        self.path = self.root / "reference.sched"
        self.env = {"CTI_HOME": str(ROOT)}
        self.schedule = read_schedule(self.path, self.env)
        self.data = schedule_payload(self.schedule, self.path, self.env)

    def context(self, cls=ClassicContext, **options):
        snapshot = failure_snapshot(self.schedule, self.path, self.env, True, days=["fri"], **options)
        return cls(self.data, snapshot, {}, (0, "fri", set(), set()))

    def test_large_log_scanned_once_and_unrelated_log_not_opened(self):
        original = self.alpha.read_bytes()
        with self.alpha.open("wb") as stream:
            stream.write((b"#" * 1023 + b"\n") * 8193)
            stream.write(original)
        with patch.object(Path, "read_bytes", side_effect=AssertionError("unexpected full log read")):
            ctx = self.context(read_logs=False)
            self.assertIsNone(ctx.cells[str(self.alpha)]["sha256"])
            result = {}
            with patch("os.open", wraps=os.open) as opened:
                ctx.add({"mode": "selected", "comments": dict.fromkeys(ctx.daily, "reviewed")}, "11/13/26", result)
            self.assertEqual([call.args[0] for call in opened.call_args_list], [str(self.alpha)])
            self.assertEqual(len(result), 3)

    def test_default_export_still_hashes_logs_and_dashboard_checks_digest(self):
        ctx = self.context(Context)
        self.assertEqual(ctx.cells[str(self.alpha)]["sha256"], sha256(self.alpha.read_bytes()).hexdigest())
        ctx.verify(ctx.daily.values())
        with self.alpha.open("a") as stream:
            stream.write("# later edit\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            ctx.verify(ctx.daily.values())

    def test_same_diagnostic_expansion_checks_other_affected_log(self):
        ctx = self.context(read_logs=False)
        seed = next(key for key, entry in ctx.daily.items() if entry["test"].endswith("B.c"))
        self.beta.unlink()
        result = {}
        with self.assertRaisesRegex(ValueError, "missing"):
            ctx.add({"mode": "same_message", "comments": {seed: "reviewed"}}, "11/13/26", result)
        self.assertEqual(result, {})

    def test_missing_or_reclassified_failure(self):
        ctx = self.context(read_logs=False)
        original = self.alpha.read_text()
        for updated in (original.replace("C.c", "Z.c"),
                        original + "\n# Total Number of COMPILATION FAILURES = 1\nRegression/Reference/C.c\n"):
            self.alpha.write_text(updated)
            with self.assertRaisesRegex(ValueError, "no longer matches"):
                ctx.verify(ctx.daily.values())

    def test_latin1_summary_uses_classic_cache_parser(self):
        ctx = self.context(read_logs=False)
        text = "# Total Number of PASSES = 1\r\nok.c\r\n# Total Number of FAILURES = 1\r\ncafé.c\r\n"
        self.alpha.write_bytes(text.encode("latin-1"))
        failures = summary_failures(text)
        self.assertEqual(failures, {"café.c": "FAILURES"})
        ctx.verify([{"log": str(self.alpha), "test": name, "type": kind} for name, kind in failures.items()])

    def test_linked_missing_unreadable_and_nonregular_logs(self):
        ctx = self.context(read_logs=False)
        with patch("os.access", return_value=False):
            self.assertIsNone(log_revision(self.alpha))
        self.alpha.unlink()
        for create in (lambda: None, lambda: self.alpha.symlink_to(self.beta),
                       lambda: os.link(self.beta, self.alpha), lambda: os.mkfifo(self.alpha)):
            create()
            self.assertIsNone(log_revision(self.alpha))
            with self.assertRaises(ValueError):
                ctx.verify(ctx.daily.values())
            self.alpha.unlink(missing_ok=True)

    def test_log_mutation_and_atomic_replacement_during_scan(self):
        ctx = self.context(read_logs=False)
        for replace in (False, True):
            before = log_revision(self.alpha)

            def change_log(lines):
                yield from iter_summary_failures(lines)
                if replace:
                    copy = self.alpha.with_suffix(".new")
                    copy.write_bytes(self.alpha.read_bytes())
                    copy.replace(self.alpha)
                else:
                    with self.alpha.open("a") as stream:
                        stream.write("# concurrent edit\n")

            with patch("lib.classic_annotation_logs.iter_summary_failures", change_log):
                with self.assertRaisesRegex(ValueError, "changed"):
                    ctx.verify(ctx.daily.values())
            self.assertNotEqual(before, log_revision(self.alpha))


if __name__ == "__main__":
    unittest.main()
