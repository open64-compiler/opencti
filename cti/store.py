"""Durable single-writer metadata journal, SQLite projection, and artifact objects."""

from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from . import projection
from .records import StoreError, canonical, digest_value, identifier, normalize, references

HEAD = "opencti.store-head/v1"
TRANSACTION = "opencti.store-transaction/v1"
CHECKPOINT = "opencti.store-checkpoint/v1"
DIRECTORIES = ("journal", "checkpoints", "objects")


class ArtifactTooLarge(StoreError):
    """The requested object exceeds the caller's read limit."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def sync_dir(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def boundary(name):
    """Hook for the fault-injection tests that kill the current writer."""


def atomic_write(path, data, before_rename=None, *, mode=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pending-", delete=False) as temporary:
        try:
            temporary.write(data)
            if mode is not None:
                os.fchmod(temporary.fileno(), mode)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            if before_rename:
                boundary(before_rename)
            os.replace(temporary.name, path)
            sync_dir(path.parent)
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def read_file(path):
    try:
        if path.is_symlink() or not path.is_file():
            raise OSError("expected a regular file")
        return path.read_bytes()
    except OSError as exc:
        raise StoreError(f"missing or unreadable store file {path.name}") from exc


def decode(raw):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise StoreError("invalid JSON in retained store metadata") from exc


def sequence(value):
    return type(value) is int and 0 <= value <= 2**63 - 1


def validate_entry(entry, number, previous):
    if not isinstance(entry, dict) or set(entry) != {"schema", "transaction_id", "sequence", "previous", "records"}:
        raise StoreError("invalid journal transaction")
    if entry["schema"] != TRANSACTION or not sequence(entry["sequence"]):
        raise StoreError("unsupported journal transaction version")
    if entry["sequence"] != number or entry["previous"] != previous:
        raise StoreError("journal sequence or previous digest does not match")
    if not identifier(entry["transaction_id"]) or entry["records"] != normalize(entry["records"]):
        raise StoreError("invalid transaction identity or records")


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.database = self.root / "projection.sqlite3"

    @classmethod
    def create(cls, root):
        """Create a new store in a path that does not already exist."""
        store = cls(root)
        store.create_layout()
        atomic_write(store.root / "head.json", canonical({
            "schema": HEAD, "sequence": 0, "digest": None, "checkpoint": None,
        }))
        return store

    def create_layout(self):
        self.root.mkdir(mode=0o700)
        for name in DIRECTORIES:
            (self.root / name).mkdir(mode=0o700)
        sync_dir(self.root)
        sync_dir(self.root.parent)

    @contextmanager
    def locked(self):
        if self.root.is_symlink() or not self.root.is_dir():
            raise StoreError("store root must be a real directory")
        for name in DIRECTORIES:
            directory = self.root / name
            if directory.is_symlink() or not directory.is_dir():
                raise StoreError(f"missing or invalid store directory {name}")
        with (self.root / ".writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def journal_file(self, number):
        return self.root / "journal" / f"{number:020d}.json"

    def checkpoint_file(self, point):
        return self.root / "checkpoints" / f"{point['sequence']:020d}-{point['digest']}.json"

    def object_file(self, digest):
        return self.root / "objects" / digest_value(digest)

    def open_verified_object(self, digest, max_bytes=None, *, snapshot=False):
        """Return a verified stream and its size using bounded reads."""
        path = self.object_file(digest)
        stream = retained = None
        try:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                stream = os.fdopen(descriptor, "rb")
            finally:
                os.close(directory)
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise OSError("artifact must be an unlinked regular object")
            if max_bytes is not None and before.st_size > max_bytes:
                raise ArtifactTooLarge("artifact exceeds the read limit")
            if snapshot:
                retained = tempfile.TemporaryFile()
            checksum = hashlib.sha256()
            remaining = before.st_size
            while remaining:
                block = stream.read(min(remaining, 256 * 1024))
                if not block:
                    raise StoreError(f"artifact was truncated during verification for {digest}")
                checksum.update(block)
                if retained is not None:
                    retained.write(block)
                remaining -= len(block)
            after = os.fstat(stream.fileno())
            if checksum.hexdigest() != digest or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise StoreError(f"artifact digest mismatch for {digest}")
            if retained is not None:
                stream.close()
                stream = retained
            stream.seek(0)
            return stream, before.st_size
        except BaseException as exc:
            if stream:
                stream.close()
            if retained and retained is not stream:
                retained.close()
            if isinstance(exc, OSError):
                raise StoreError(f"missing or unreadable store file {digest}") from exc
            raise

    def read_object(self, digest, max_bytes=None):
        stream, size = self.open_verified_object(digest, max_bytes)
        with stream:
            data = stream.read(size)
        if len(data) != size or sha256(data) != digest:
            raise StoreError(f"artifact digest mismatch for {digest}")
        return data

    def verify_object(self, digest):
        stream, _ = self.open_verified_object(digest)
        stream.close()

    def history(self):
        head = decode(read_file(self.root / "head.json"))
        if not isinstance(head, dict) or head.get("schema") != HEAD or not sequence(head.get("sequence")):
            raise StoreError("unsupported or invalid store head")
        if set(head) != {"schema", "sequence", "digest", "checkpoint"}:
            raise StoreError("unexpected store head fields")
        point, head_seq = head["checkpoint"], head["sequence"]
        if head_seq:
            digest_value(head["digest"])
        records = []
        previous = None
        if point is not None:
            if not isinstance(point, dict) or set(point) != {"sequence", "digest"}:
                raise StoreError("invalid checkpoint reference")
            if not sequence(point["sequence"]) or not 0 <= point["sequence"] <= head_seq:
                raise StoreError("invalid checkpoint sequence")
            digest_value(point["digest"])
            raw = read_file(self.checkpoint_file(point))
            if sha256(raw) != point["digest"]:
                raise StoreError("checkpoint digest does not match the store head")
            checkpoint = decode(raw)
            if not isinstance(checkpoint, dict) or checkpoint.get("schema") != CHECKPOINT:
                raise StoreError("unsupported checkpoint schema")
            entries = checkpoint.get("entries")
            if not isinstance(entries, list) or len(entries) != point["sequence"]:
                raise StoreError("checkpoint entries do not match its sequence")
            for number, entry in enumerate(entries, 1):
                validate_entry(entry, number, previous)
                previous = sha256(canonical(entry))
                records.append((entry, previous))
        for number in range(len(records) + 1, head_seq + 1):
            raw = read_file(self.journal_file(number))
            entry = decode(raw)
            validate_entry(entry, number, previous)
            if raw != canonical(entry):
                raise StoreError("journal bytes do not match their canonical record")
            previous = sha256(raw)
            records.append((entry, previous))
        if previous != head["digest"]:
            raise StoreError("committed journal tail does not match the store head")
        return head, records

    def verified_history(self):
        head, records = self.history()
        digests = set()
        for entry, _ in records:
            digests.update(references(entry["records"]))
        for digest in sorted(digests):
            self.verify_object(digest)
        return head, records, digests

    def rebuild(self, records):
        with tempfile.NamedTemporaryFile(dir=self.root, prefix=".projection-", delete=False) as temporary:
            path = Path(temporary.name)
        try:
            with closing(projection.connect(path)) as db:
                with db:
                    projection.initialize(db)
                    for entry, digest in records:
                        projection.project(db, entry, digest)
            if self.database.is_symlink():
                raise StoreError("the SQLite projection must not be a symbolic link")
            os.replace(path, self.database)
            sync_dir(self.root)
        finally:
            path.unlink(missing_ok=True)

    def projection_current(self, head, records):
        if self.database.is_file() and not self.database.is_symlink():
            try:
                with closing(projection.connect(self.database)) as db:
                    schema = db.execute("PRAGMA user_version").fetchone()[0]
                    tail = db.execute("SELECT seq, digest FROM transactions ORDER BY seq DESC LIMIT 1").fetchone()
                    if schema == projection.SCHEMA and (tail or (0, None)) == (head["sequence"], head["digest"]):
                        if db.execute("PRAGMA quick_check").fetchall() == [("ok",)]:
                            return
            except sqlite3.Error:
                pass
        self.rebuild(records)

    def recover(self):
        """Verify all authoritative inputs and replace the derived SQLite projection."""
        with self.locked():
            head, records, _ = self.verified_history()
            self.rebuild(records)
            return head["sequence"]

    def inspection_records(self):
        """Read verified journal metadata even if its evidence objects are damaged."""
        with self.locked():
            _, history = self.history()
            unique = {}
            for entry, _ in history:
                for row in entry["records"]:
                    unique.setdefault((row["kind"], tuple(row["key"]), row["version"]), row)
            records = list(unique.values())
            unavailable = set()
            for digest in references(records):
                try:
                    self.verify_object(digest)
                except StoreError:
                    unavailable.add(digest)
            return records, unavailable

    def records(self):
        """Return projected metadata in original transaction and record order."""
        with self.locked():
            head, records, _ = self.verified_history()
            self.projection_current(head, records)
            with closing(projection.connect(self.database)) as db:
                return projection.snapshot(db)

    def commit(self, transaction_id, records, objects=None):
        """Install referenced bytes and durably commit a batch of versioned records."""
        if not identifier(transaction_id):
            raise StoreError("expected a transaction ID")
        records = normalize(records)
        needed = references(records)
        objects = {} if objects is None else dict(objects)
        for digest, data in objects.items():
            digest_value(digest)
            if digest not in needed or not isinstance(data, bytes) or sha256(data) != digest:
                raise StoreError("object bytes must match a digest referenced by the batch")
        with self.locked():
            head, history, _ = self.verified_history()
            self.projection_current(head, history)
            with closing(projection.connect(self.database)) as db:
                original = db.execute("SELECT seq, request FROM transactions WHERE id=?", (transaction_id,)).fetchone()
                if original:
                    if original[1] != projection.as_text(records):
                        raise StoreError("conflicting transaction ID")
                    return original[0]

                number = head["sequence"] + 1
                entry = {
                    "schema": TRANSACTION, "transaction_id": transaction_id, "sequence": number,
                    "previous": head["digest"], "records": records,
                }
                raw = canonical(entry)
                digest = sha256(raw)
                with db:
                    # Validate all metadata and project changes in an uncommitted SQLite transaction.
                    projection.project(db, entry, digest, protect_evidence=True)
                    for reference in sorted(needed):
                        path = self.object_file(reference)
                        if not path.exists() and not path.is_symlink() and reference in objects:
                            atomic_write(path, objects[reference], "before_object_rename")
                        self.read_object(reference)
                    atomic_write(self.journal_file(number), raw)
                    boundary("before_journal_commit")
                    atomic_write(self.root / "head.json", canonical({**head, "sequence": number, "digest": digest}))
                    boundary("after_journal_commit")
                boundary("after_sqlite_commit")
                return number

    def checkpoint(self):
        """Publish a durable self-contained checkpoint of the committed transaction prefix."""
        with self.locked():
            head, records, _ = self.verified_history()
            raw = canonical({"schema": CHECKPOINT, "entries": [entry for entry, _ in records]})
            point = {"sequence": head["sequence"], "digest": sha256(raw)}
            atomic_write(self.checkpoint_file(point), raw)
            atomic_write(self.root / "head.json", canonical({**head, "checkpoint": point}))
            return point

    def export(self, destination):
        """Copy a verified checkpoint, committed tail and referenced objects to a new root."""
        target = Store(destination)
        with self.locked():
            head, records, digests = self.verified_history()
            # Validate referential integrity before publishing a restorable backup.
            self.projection_current(head, records)
            target.create_layout()
            point = head["checkpoint"]
            if point is not None:
                atomic_write(target.checkpoint_file(point), read_file(self.checkpoint_file(point)))
            start = point["sequence"] if point is not None else 0
            for number in range(start + 1, head["sequence"] + 1):
                atomic_write(target.journal_file(number), read_file(self.journal_file(number)))
            for digest in sorted(digests):
                atomic_write(target.object_file(digest), self.read_object(digest))
            atomic_write(target.root / "head.json", canonical(head))
        return target
