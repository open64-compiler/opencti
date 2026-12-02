"""Versioned record shapes and artifact references used by the Phase 1 store."""

import hashlib
import json
import re

KEY_LENGTH = {
    "campaign": 1, "run": 2, "test": 2, "attempt": 4, "phase": 5,
    "event": 5, "baseline": 1, "annotation": 1, "manifest": 4,
    "collection": 4, "pin": 1, "session": 5,
}
SHA256 = re.compile(r"[0-9a-f]{64}")


class StoreError(ValueError):
    """The store cannot safely accept or recover this state."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def identity(kind, key):
    return hashlib.sha256(canonical([kind, key])).hexdigest()


def digest_value(value):
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise StoreError("expected a lowercase SHA-256 digest")
    return value


def identifier(value):
    return isinstance(value, str) and bool(value) and "\0" not in value


def revision(value):
    return type(value) is int and 1 <= value <= 2**63 - 1


def manifest_entries(data):
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise StoreError("expected a manifest entry list")
    paths = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"path", "required", "sha256"}:
            raise StoreError("expected manifest path, required flag, and digest")
        path = entry["path"]
        if not identifier(path) or any(part in ("", ".", "..") for part in path.split("/")):
            raise StoreError("expected a relative logical artifact path")
        if path in paths or type(entry["required"]) is not bool:
            raise StoreError("duplicate manifest path or invalid required flag")
        paths.add(path)
        if entry["sha256"] is not None:
            digest_value(entry["sha256"])
    missing = any(entry["required"] and entry["sha256"] is None for entry in entries)
    if data.get("state") not in ("pending", "incomplete" if missing else "verified"):
        raise StoreError("manifest state does not match required object availability")
    return entries


def normalize(records):
    if not isinstance(records, list) or not records:
        raise StoreError("expected a nonempty batch of records")
    try:
        records = json.loads(canonical(records))
    except (TypeError, ValueError) as exc:
        raise StoreError("records must be valid JSON") from exc
    for row in records:
        if not isinstance(row, dict) or set(row) - {"kind", "key", "version", "data", "objects"}:
            raise StoreError("unexpected record fields")
        kind, key, version, data = (row.get(field) for field in ("kind", "key", "version", "data"))
        if not isinstance(kind, str) or kind not in KEY_LENGTH:
            raise StoreError("unsupported record kind")
        if not isinstance(key, list) or len(key) != KEY_LENGTH[kind] or not all(map(identifier, key)):
            raise StoreError(f"invalid {kind} identity")
        if not revision(version) or not isinstance(data, dict):
            raise StoreError("expected a positive record version and a JSON data object")
        objects = row.setdefault("objects", [])
        if not isinstance(objects, list):
            raise StoreError("expected a list of object digests")
        row["objects"] = sorted({digest_value(digest) for digest in objects})
        if kind in ("event", "baseline") and version != 1:
            raise StoreError(f"{kind} records are immutable")
        if kind == "event" and not revision(data.get("sequence")):
            raise StoreError("expected a positive event sequence")
        if kind == "manifest":
            manifest_entries(data)
        if kind == "pin":
            digest_value(data.get("sha256"))
        if kind == "collection" and (
            not revision(data.get("manifest_version")) or data.get("state") not in ("pending", "incomplete", "acknowledged")
        ):
            raise StoreError("expected collection state and manifest version")
        if kind == "attempt" and data.get("baseline_id") is not None and not identifier(data["baseline_id"]):
            raise StoreError("invalid attempt baseline ID")
    return records


def references(records):
    digests = set()
    for row in records:
        digests.update(row["objects"])
        if row["kind"] == "manifest":
            digests.update(entry["sha256"] for entry in row["data"]["entries"] if entry["sha256"] is not None)
        elif row["kind"] == "pin":
            digests.add(row["data"]["sha256"])
    return digests
