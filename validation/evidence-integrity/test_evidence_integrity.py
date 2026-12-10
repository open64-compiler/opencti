"""Exercise capture invariants and private session mounts on disposable fixtures."""

from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cti.catalog import Catalog
from cti.ingest import Batch, row
from cti.native_catalog import prepare, resolve_plan, retained_plan
from cti.records import StoreError, identity
from cti.snapshots import Entry, archive_entries, file_bytes, pack
from cti.store import Store, sha256
from tools.cti_session.capture import SessionError, snapshot_archives
from tools.cti_session.cli import Sessions
from tools.cti_session.runtime import extract_tree


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.create(self.root / "store")
        self.original = ["gcc", "first", "case", "original"]
        self.capture("first", b"first baseline", "failed")

    def capture(self, run, baseline, status, parent=None):
        key = ["gcc", run, "case", "original"]
        batch = Batch()
        digest = batch.data(baseline)
        baseline_id = "native-master:" + digest
        batch.add("campaign", ["gcc"], {"label": "GCC"})
        batch.add("run", key[:2], {"label": run, "state": "completed", "native_plan_id": digest})
        batch.add("test", ["gcc", "case"], {"label": "Case"})
        batch.add("baseline", [baseline_id], {"sha256": digest}, [digest])
        batch.add("attempt", key, {"status": status, "native_baseline_id": baseline_id,
                                  "native_replay": {"baseline_sha256": digest},
                                  **({"rerun_of_attempt": parent} if parent else {})})
        batch.add("phase", [*key, "compare"], {"outcome": status})
        batch.artifact(key, {"expected.out": baseline, "observed.out": b"promoted baseline"})
        batch.add("pin", ["native-retention:" + identity("attempt", key)], {"sha256": digest}, [digest])
        batch.add("collection", key, {"state": "acknowledged", "manifest_version": 1})
        self.store.commit(run, batch.records, batch.objects)
        return key

    def test_new_baseline_and_attempt_leave_original_capture_intact(self):
        original_id = identity("attempt", self.original)
        before = [r for r in self.store.records() if self.original == r["key"][:4]]
        same = self.capture("rerun", b"first baseline", "failed", original_id)
        promoted = self.capture("promoted", b"promoted baseline", "passed")
        self.store.recover()
        snapshot = Catalog(self.store)
        earlier = snapshot.items["attempt"][original_id]
        self.assertEqual(earlier["status"], "failed")
        self.assertEqual(self.store.read_object(snapshot.baselines[earlier["baseline_id"]]["sha256"]), b"first baseline")
        self.assertEqual(earlier["baseline_id"], snapshot.items["attempt"][identity("attempt", same)]["baseline_id"])
        self.assertNotEqual(earlier["baseline_id"], snapshot.items["attempt"][identity("attempt", promoted)]["baseline_id"])
        self.assertEqual(snapshot.items["attempt"][identity("attempt", same)]["rerun_of_attempt"], original_id)
        self.assertEqual([r for r in self.store.records() if self.original == r["key"][:4]], before)

    def test_real_native_plan_rerun_uses_old_packet_after_master_promotion(self):
        master = "groups/Regression/Fixture/Masters/case.out"
        entries = {
            "run.opt": Entry(0o644, b"export SELECTIONS=Regression/Fixture\nexport CC=/opt/open64/bin/opencc\n"),
            "groups/Regression/Fixture/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\nOUTPUT_COMPARE=true\nMASTER_FILE_PATH=../Masters\n"),
            "groups/Regression/Fixture/Src/case.c": Entry(0o644, b"int main(void) {return 0;}\n"),
            master: Entry(0o644, b"original master"),
        }
        image = "sha256:" + "f" * 64
        with patch("cti.native_catalog.DockerWorker.preflight"):
            first = resolve_plan(self.store, pack(entries), image, native_only=True)
            original = prepare(self.store, first["id"], "original-native")
            entries[master] = Entry(0o644, b"reviewed new master")
            promoted = resolve_plan(self.store, pack(entries), image, native_only=True)
        rerun = prepare(self.store, first["id"], "new-rerun", rerun_of="original-native")
        fresh = prepare(self.store, promoted["id"], "with-promoted-master")
        self.assertNotEqual(original["attempts"], rerun["attempts"])
        self.assertEqual(rerun["rerun_of"], original["run_id"])
        for result, expected in [(rerun, b"original master"), (fresh, b"reviewed new master")]:
            plan = retained_plan(self.store, result["plan_id"])
            self.assertEqual(file_bytes(archive_entries(self.store.read_object(plan["inputs_sha256"])), master), expected)

    def test_rejects_replacing_the_captured_baseline_manifest_pin_or_verdict(self):
        promoted = self.capture("promoted", b"promoted baseline", "passed")
        records = self.store.records()
        replacement = next(r["data"]["native_baseline_id"] for r in records
                           if r["kind"] == "attempt" and r["key"] == promoted)
        for kind, change in [
            ("attempt", {"native_baseline_id": replacement}),
            ("attempt", {"status": "passed"}),
            ("manifest", {"entries": []}),
            ("collection", {"state": "pending"}),
            ("pin", {"sha256": sha256(b"promoted baseline")}),
        ]:
            with self.subTest(kind=kind, change=change):
                key = ["native-retention:" + identity("attempt", self.original)] if kind == "pin" else self.original
                original = next(r for r in records if r["kind"] == kind and r["key"] == key)
                changed = {**original, "version": 2, "data": {**original["data"], **change}}
                with self.assertRaisesRegex(StoreError, "immutable"):
                    self.store.commit("replace-capture", [changed])
                self.assertEqual(self.store.records(), records)

    def test_partial_collection_can_fill_missing_files_but_cannot_replace_bytes(self):
        run = ["gcc", "partial"]
        key = [*run, "case", "original"]
        partial = Batch()
        partial.add("run", run, {"label": "Partial"})
        partial.add("attempt", key, {"status": "incomplete"})
        partial.artifact(key, {"stdout": b"first bytes"}, missing=("stderr",))
        self.store.commit("partial", partial.records, partial.objects)
        changed = Batch()
        changed.artifact(key, {"stdout": b"different bytes", "stderr": b"available"})
        changed.records[0]["version"] = 2
        with self.assertRaisesRegex(StoreError, "cannot replace captured bytes"):
            self.store.commit("replace-partial", changed.records, changed.objects)
        completed = Batch()
        completed.artifact(key, {"stdout": b"first bytes", "stderr": b"available"})
        completed.records[0]["version"] = 2
        completed.add("collection", key, {"state": "acknowledged", "manifest_version": 2})
        self.store.commit("completed-partial", completed.records, completed.objects)


class SessionIsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sessions = Sessions(self.root)
        self.sessions.docker = Mock()
        self.session = {
            "session_id": "b" * 32, "image": {"id": "sha256:" + "c" * 64},
            "trees": [{"destination": "/work", "read_only": False, "volume": "private-work"},
                      {"destination": "/master", "read_only": True, "volume": "private-master"}],
        }
        self.labels = self.sessions.labels(self.session)

    def test_reopen_rejects_writable_baseline_and_host_backed_volume(self):
        container = {"Image": self.session["image"]["id"], "Config": {"Labels": self.labels},
                     "Mounts": [
                         {"Type": "bind", "Destination": "/cti-launch", "Source": str(self.root / "launch"), "RW": False},
                         {"Type": "volume", "Destination": "/work", "Name": "private-work", "RW": True},
                         {"Type": "volume", "Destination": "/master", "Name": "private-master", "RW": False},
                     ]}
        volume = {"Labels": self.labels, "Driver": "local", "Options": None}
        self.sessions.docker.inspect.return_value = volume
        self.sessions.verify_mounts(self.root, self.session, container)
        container["Mounts"][-1]["RW"] = True
        with self.assertRaisesRegex(SessionError, "write mode"):
            self.sessions.verify_mounts(self.root, self.session, container)
        container["Mounts"][-1]["RW"] = False
        self.sessions.docker.inspect.return_value = {**volume, "Options": {"device": str(self.root)}}
        with self.assertRaisesRegex(SessionError, "without host bindings"):
            self.sessions.verify_mounts(self.root, self.session, container)

    def test_two_workspaces_materialize_independent_source_copies(self):
        original = self.root / "captured.tar"
        source = b"original source"
        with tarfile.open(original, "w") as archive:
            entry = tarfile.TarInfo("work/case.c")
            entry.size, entry.mode = len(source), 0o644
            archive.addfile(entry, BytesIO(source))
        digest = sha256(original.read_bytes())
        for name in ("session-a", "session-b"):
            payload = self.root / name
            payload.mkdir()
            spec = {"trees": [{"source": {"archive": str(original), "prefix": "work", "sha256": digest}}]}
            snapshot_archives(spec, payload)
            tree = payload / "tree"
            tree.mkdir()
            extract_tree(payload / spec["trees"][0]["source"]["archive"], "work", tree, "/work", ["/work"])
        (self.root / "session-a/tree/case.c").write_bytes(b"edited copy")
        self.assertEqual((self.root / "session-b/tree/case.c").read_bytes(), source)
        self.assertEqual(sha256(original.read_bytes()), digest)


if __name__ == "__main__":
    unittest.main()
