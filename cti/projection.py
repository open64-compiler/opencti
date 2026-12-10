"""SQLite projection of committed OpenCTI metadata transactions."""

import json
import sqlite3

from .records import KEY_LENGTH, StoreError, canonical, digest_value

SCHEMA = 1

PARENTS = {
    "run": ("campaign",), "test": ("campaign",), "attempt": ("run", "test"),
    "phase": ("attempt",), "event": ("attempt",), "manifest": ("attempt",),
    "collection": ("attempt",), "session": ("attempt",),
}


def connect(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("PRAGMA synchronous=FULL")
    return db


def initialize(db):
    db.executescript("""
        CREATE TABLE transactions (id TEXT PRIMARY KEY, seq INTEGER UNIQUE, digest TEXT NOT NULL, request TEXT NOT NULL);
        CREATE TABLE event_clock (attempt TEXT PRIMARY KEY, sequence INTEGER NOT NULL);
        CREATE TABLE manifest_entries (
            manifest TEXT, version INTEGER, path TEXT COLLATE BINARY, required INTEGER, sha256 TEXT,
            PRIMARY KEY (manifest, version, path)
        );
    """)
    for kind in KEY_LENGTH:
        db.execute(f"""CREATE TABLE record_{kind} (
            identity TEXT COLLATE BINARY, version INTEGER, seq INTEGER, position INTEGER, record TEXT NOT NULL,
            PRIMARY KEY (identity, version)
        )""")
    db.execute(f"PRAGMA user_version={SCHEMA}")


def as_text(value):
    return canonical(value).decode("utf-8")


def lookup(db, kind, key, version=None, *, before=None):
    sql = f"SELECT record FROM record_{kind} WHERE identity = ?"
    if version is None:
        params = (as_text(key),)
        if before is not None:
            sql += " AND seq < ?"
            params += (before,)
        row = db.execute(sql + " ORDER BY version DESC LIMIT 1", params).fetchone()
    else:
        row = db.execute(sql + " AND version = ?", (as_text(key), version)).fetchone()
    return json.loads(row[0]) if row else None


def parent_key(kind, key):
    if kind == "test":
        return [key[0], key[2]]
    return key[:KEY_LENGTH[kind]]


def validate_links(db, kind, key, data, latest):
    for parent in PARENTS.get(kind, ()):
        if lookup(db, parent, parent_key(parent, key)) is None:
            raise StoreError(f"{kind} references a missing {parent}")
    if kind == "attempt":
        baseline = data.get("baseline_id")
        if latest and latest["data"].get("baseline_id") != baseline:
            raise StoreError("attempt baseline identity is immutable")
        if baseline is not None and lookup(db, "baseline", [baseline]) is None:
            raise StoreError("attempt references a missing baseline")
    elif kind == "collection":
        manifest = lookup(db, "manifest", key, data["manifest_version"])
        if manifest is None or (data["state"] == "acknowledged" and manifest["data"]["state"] != "verified"):
            raise StoreError("collection acknowledgement requires a verified manifest")


def protect_capture(db, row, latest, sequence):
    """Apply the evidence contract to new transactions, even on older stores."""
    kind, key, data = (row[field] for field in ("kind", "key", "data"))
    previous = latest["data"] if latest else {}
    if kind in {"pin", "phase", "session"} and latest:
        raise StoreError(f"captured {kind} is immutable")
    if kind == "phase":
        capture = lookup(db, "manifest", key[:4], before=sequence)
        if capture and capture["data"]["state"] == "verified":
            raise StoreError("captured attempt phases are immutable")
    if kind == "baseline" and "sha256" in data and digest_value(data["sha256"]) not in row["objects"]:
        raise StoreError("a baseline must reference its captured bytes")
    if kind == "manifest" and latest:
        if previous["state"] == "verified":
            raise StoreError("verified attempt manifest is immutable")
        entries = {entry["path"]: entry for entry in data["entries"]}
        for entry in previous["entries"]:
            if entry["sha256"] is not None and entries.get(entry["path"]) != entry:
                raise StoreError("a partial collection cannot replace captured bytes")
    if kind == "collection":
        if previous.get("state") == "acknowledged":
            raise StoreError("acknowledged collection is immutable")
        current = lookup(db, "manifest", key)
        if data["state"] == "acknowledged" and current and data["manifest_version"] != current["version"]:
            raise StoreError("collection acknowledgement must reference the current manifest")
    if kind == "run" and latest:
        for field in ("native_plan_id", "docker_plan", "remote_plan", "rerun_of"):
            if field in previous and data.get(field) != previous[field]:
                raise StoreError(f"run {field} is immutable")
    if kind != "attempt":
        return

    if latest:
        for field in ("native_plan_id", "native_baseline_id", "native_replay", "rerun_of_attempt"):
            if field in previous and data.get(field) != previous[field]:
                raise StoreError(f"attempt {field} is immutable")

    native_baseline = data.get("native_baseline_id")
    if native_baseline is not None:
        baseline = lookup(db, "baseline", [native_baseline]) if isinstance(native_baseline, str) else None
        if not baseline:
            raise StoreError("attempt references a missing native baseline")
        expected = (data.get("native_replay") or {}).get("baseline_sha256")
        if expected is not None and baseline["data"].get("sha256") != expected:
            raise StoreError("the native replay master differs from the captured baseline")
        if data.get("baseline_id") not in (None, native_baseline):
            raise StoreError("attempt has conflicting baseline identities")
    if latest:
        # Publishers may attach the verdict and manifest together, in either
        # order. Future transactions may update live status, not the capture.
        capture = lookup(db, "manifest", key, before=sequence)
        if capture and capture["data"]["state"] == "verified":
            fields = set(previous) | set(data)
            fields.discard("remote_status")
            if any(data.get(field) != previous.get(field) for field in fields) or row["objects"] != latest["objects"]:
                raise StoreError("captured attempt is immutable")
            before = previous.get("remote_status", {})
            after = data.get("remote_status", {})
            for field in ("manifest_sha256", "collection"):
                if before.get(field) != after.get(field):
                    raise StoreError("captured remote collection identity is immutable")


def project(db, entry, digest, *, protect_evidence=False):
    seq, records = entry["sequence"], entry["records"]
    db.execute("INSERT INTO transactions VALUES (?, ?, ?, ?)", (
        entry["transaction_id"], seq, digest, as_text(records),
    ))
    for position, row in enumerate(records):
        kind, key, version, data = (row[field] for field in ("kind", "key", "version", "data"))
        original = lookup(db, kind, key, version)
        if original is not None:
            if original != row:
                raise StoreError(f"conflicting {kind} identity and version")
            continue
        latest = lookup(db, kind, key)
        if version != (latest["version"] + 1 if latest else 1):
            raise StoreError(f"nonconsecutive {kind} record version")
        validate_links(db, kind, key, data, latest)
        if protect_evidence:
            protect_capture(db, row, latest, seq)
        if kind == "event":
            attempt = as_text(key[:4])
            previous = db.execute("SELECT sequence FROM event_clock WHERE attempt=?", (attempt,)).fetchone()
            if previous is not None and data["sequence"] <= previous[0]:
                raise StoreError("event sequence must increase within an attempt")
            db.execute("""INSERT INTO event_clock VALUES (?, ?)
                          ON CONFLICT(attempt) DO UPDATE SET sequence=excluded.sequence""",
                       (attempt, data["sequence"]))
        if kind == "manifest":
            db.executemany("INSERT INTO manifest_entries VALUES (?, ?, ?, ?, ?)", [
                (as_text(key), version, item["path"], item["required"], item["sha256"])
                for item in data["entries"]
            ])
        db.execute(f"INSERT INTO record_{kind} VALUES (?, ?, ?, ?, ?)",
                   (as_text(key), version, seq, position, as_text(row)))


def snapshot(db):
    rows = []
    for kind in KEY_LENGTH:
        rows.extend(db.execute(f"SELECT seq, position, record FROM record_{kind}"))
    return [json.loads(record) for _, _, record in sorted(rows)]
