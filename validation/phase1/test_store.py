"""P1-02 fault injection and exact metadata and artifact recovery."""

import json
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cti.records import StoreError
from cti.store import Store, canonical, sha256

ATTEMPT = ["alpha", "run-1", "test-1", "attempt-1"]
SOURCE = b"int main(void) { return 0; }\n"
DIGEST = sha256(SOURCE)
ORACLE = b"0\n"
ORACLE_DIGEST = sha256(ORACLE)

KILL_WRITER = """
import json
import os
from pathlib import Path
import signal
import sys
from cti import store

root, failure, data = sys.argv[1:]
record = json.loads(data)

def kill_at_boundary(name):
    if name == failure:
        os.kill(os.getpid(), signal.SIGKILL)

store.boundary = kill_at_boundary
store.Store(Path(root)).commit("artifact-tx", [record], {record["data"]["entries"][0]["sha256"]: b"0\\n"})
"""


def row(kind, key, data, *, version=1, objects=None):
    record = {"kind": kind, "key": key, "data": data, "version": version}
    if objects is not None:
        record["objects"] = objects
    return record


def initial_records():
    return [
        row("campaign", ["alpha"], {"name": "measured alpha"}),
        row("run", ["alpha", "run-1"], {"source": "phase0"}),
        row("test", ["alpha", "test-1"], {"logical_path": "Regression/Reference/A.c"}),
        row("baseline", ["oracle-1"], {"name": "approved oracle"}, objects=[ORACLE_DIGEST]),
        row("attempt", ATTEMPT, {"baseline_id": "oracle-1", "raw_status": "UNKNOWN_RAW"}),
    ]


def manifest(path, digest, *, version=1, state="verified"):
    return row("manifest", ATTEMPT, {
        "state": state, "entries": [{"path": path, "required": True, "sha256": digest}],
    }, version=version)


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def fresh(self, name):
        store = Store.create(self.root / name)
        self.assertEqual(store.commit("initial", initial_records(), {ORACLE_DIGEST: ORACLE}), 1)
        return store

    def test_writer_death_before_and_after_commit_boundaries(self):
        for failure, committed in (
            ("before_object_rename", False), ("before_journal_commit", False),
            ("after_journal_commit", True), ("after_sqlite_commit", True),
        ):
            with self.subTest(failure=failure):
                store = Store.create(self.root / failure)
                # Start with a separate referenced object so this install must rename a new one.
                records = initial_records()
                records[3]["objects"] = [DIGEST]
                store.commit("initial", records, {DIGEST: SOURCE})
                record = manifest("output.txt", ORACLE_DIGEST)
                result = subprocess.run(
                    [sys.executable, "-B", "-c", KILL_WRITER, str(store.root), failure, json.dumps(record)],
                    capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, -signal.SIGKILL, result.stderr.decode())
                restarted = Store(store.root)
                self.assertEqual(restarted.recover(), 2 if committed else 1)
                installed = [item for item in restarted.records() if item["kind"] == "manifest"]
                self.assertEqual(len(installed), int(committed))
                self.assertEqual(restarted.commit("artifact-tx", [record], {ORACLE_DIGEST: ORACLE}), 2)
                self.assertEqual(restarted.commit("artifact-tx", [record]), 2)
                self.assertEqual(restarted.read_object(ORACLE_DIGEST), ORACLE)
                manifests = [item for item in restarted.records() if item["kind"] == "manifest"]
                self.assertEqual(len(manifests), 1)

    def test_rcv_01_restores_checkpoint_and_tail_after_losing_sqlite(self):
        store = self.fresh("live")
        first_annotation = row("annotation", ["known-1"], {"raw_tag": "KF", "comment": "original"})
        store.commit("annotation-1", [first_annotation])
        checkpoint = store.checkpoint()
        self.assertEqual(checkpoint["sequence"], 2)

        record = manifest("Case.c", DIGEST)
        record["data"]["entries"].append({"path": "case.c", "required": True, "sha256": ORACLE_DIGEST})
        event = row("event", ATTEMPT + ["compile-finished"], {"sequence": 1, "raw_tag": "CompileErr"})
        additions = [
            row("attempt", ATTEMPT, {"baseline_id": "oracle-1", "resolved_options": {"OPT_LEVEL": 2}}, version=2),
            row("phase", ATTEMPT + ["compile"], {"diagnostic_signal": "SIGSEGV", "process_signal": "SIGILL"}),
            row("annotation", ["known-1"], {"raw_tag": "KF", "comment": "reviewed"}, version=2),
            event, record,
            row("collection", ATTEMPT, {"state": "acknowledged", "manifest_version": 1}),
            row("pin", ["retained-case"], {"sha256": DIGEST}),
            row("session", ATTEMPT + ["session-1"], {"capsule": "cti-session/v1"}),
        ]
        self.assertEqual(store.commit("after-checkpoint", additions, {DIGEST: SOURCE}), 3)
        self.assertEqual(store.commit("duplicate-event", [event]), 4)
        with self.assertRaisesRegex(StoreError, "conflicting event"):
            store.commit("changed-event", [{**event, "data": {"sequence": 1, "raw_tag": "Different"}}])
        with self.assertRaisesRegex(StoreError, "event sequence"):
            store.commit("out-of-order", [row("event", ATTEMPT + ["other"], {"sequence": 1})])

        expected = store.records()
        self.assertEqual(sum(record["kind"] == "event" for record in expected), 1)
        self.assertEqual(len(expected), len(initial_records()) + 1 + len(additions))
        restore = store.export(self.root / "backup")
        self.assertFalse(restore.database.exists())
        self.assertFalse(restore.journal_file(1).exists())
        store.database.unlink()
        self.assertEqual(store.recover(), 4)
        self.assertEqual(restore.recover(), 4)
        self.assertEqual(store.records(), expected)
        self.assertEqual(restore.records(), expected)
        self.assertEqual(restore.read_object(DIGEST), SOURCE)
        self.assertEqual(restore.read_object(ORACLE_DIGEST), ORACLE)
        self.assertEqual(restore.commit("after-checkpoint", additions), 3)
        self.assertEqual(restore.records(), expected)
        with sqlite3.connect(restore.database) as db:
            entries = db.execute("SELECT path, sha256 FROM manifest_entries ORDER BY path").fetchall()
        self.assertEqual(entries, [("Case.c", DIGEST), ("case.c", ORACLE_DIGEST)])

    def test_rcv_02_blocks_incomplete_or_corrupt_recovery(self):
        store = self.fresh("corruption-source")
        point = store.checkpoint()
        store.commit("second", [row("run", ["alpha", "run-2"], {"raw": "completed"})])
        store.commit("third", [manifest("Case.c", DIGEST)], {DIGEST: SOURCE})
        for fault in ("missing", "truncated", "reordered", "modified", "object", "checkpoint"):
            with self.subTest(fault=fault):
                copy = store.export(self.root / fault)
                tail = copy.journal_file(3)
                if fault == "missing":
                    tail.unlink()
                elif fault == "truncated":
                    tail.write_bytes(tail.read_bytes()[:30])
                elif fault == "reordered":
                    other = copy.journal_file(2)
                    saved = other.read_bytes()
                    other.write_bytes(tail.read_bytes())
                    tail.write_bytes(saved)
                elif fault == "modified":
                    value = json.loads(tail.read_bytes())
                    value["transaction_id"] = "different"
                    tail.write_bytes(canonical(value))
                elif fault == "object":
                    copy.object_file(DIGEST).unlink()
                else:
                    copy.checkpoint_file(point).unlink()
                with self.assertRaises(StoreError):
                    copy.recover()
                self.assertFalse(copy.database.exists())

    def test_collection_states_and_atomic_rejection(self):
        store = self.fresh("states")
        pending = manifest("data", None, state="pending")
        incomplete = manifest("data", None, version=2, state="incomplete")
        store.commit("pending", [pending])
        store.commit("incomplete", [incomplete])
        acknowledgement = row("collection", ATTEMPT, {"state": "acknowledged", "manifest_version": 2})
        with self.assertRaisesRegex(StoreError, "requires a verified manifest"):
            store.commit("ack", [acknowledgement])
        with self.assertRaisesRegex(StoreError, "expected a relative"):
            store.commit("escape", [manifest("../outside", DIGEST, version=3)], {DIGEST: SOURCE})
        with self.assertRaisesRegex(StoreError, "missing or unreadable"):
            store.commit("absent", [manifest("data", DIGEST, version=3)])
        self.assertEqual(store.recover(), 3)
        verified = manifest("data", DIGEST, version=3)
        acknowledgement["data"]["manifest_version"] = 3
        self.assertEqual(store.commit("verified", [verified, acknowledgement], {DIGEST: SOURCE}), 4)
        with self.assertRaisesRegex(StoreError, "conflicting transaction ID"):
            store.commit("verified", [verified])
        self.assertEqual(store.records()[-1]["data"]["state"], "acknowledged")

    def test_rejects_change_to_an_attempt_baseline(self):
        store = self.fresh("baselines")
        with self.assertRaisesRegex(StoreError, "baseline identity is immutable"):
            store.commit("changed-baseline", [row("attempt", ATTEMPT, {}, version=2)])
        self.assertEqual(store.recover(), 1)


if __name__ == "__main__":
    unittest.main()
