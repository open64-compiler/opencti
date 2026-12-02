"""SQLite projection of committed OpenCTI metadata transactions."""

import json
import sqlite3

from .records import KEY_LENGTH, StoreError, canonical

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


def lookup(db, kind, key, version=None):
    sql = f"SELECT record FROM record_{kind} WHERE identity = ?"
    if version is None:
        row = db.execute(sql + " ORDER BY version DESC LIMIT 1", (as_text(key),)).fetchone()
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


def project(db, entry, digest):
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
