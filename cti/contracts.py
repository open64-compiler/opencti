"""Load the retained Phase 0 reader export as data for local validation."""

import hashlib
import json

REFERENCE_EXPORT = "worker/legacy-reader.stdout"


def load_reference_export(evidence):
    manifest = json.loads((evidence / "SHA256SUMS.json").read_text(encoding="utf-8"))
    raw = (evidence / REFERENCE_EXPORT).read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest.get(REFERENCE_EXPORT):
        raise ValueError("Phase 0 reader export does not match its recorded digest")
    record = json.loads(raw)
    if not isinstance(record, dict) or not isinstance(record.get("campaigns"), list):
        raise ValueError("Phase 0 reader export is missing its campaign list")
    return record
