"""Journal exact-attempt failure annotations independently of test evidence."""

from datetime import datetime, timezone
import fcntl
from http import HTTPStatus

from .api import APIError
from .records import identity

PREFIX = "known-failure:"


def validate_change(payload):
    if set(payload) != {"version", "action", "author", "comment"}:
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_annotation", "Expected version, action, author and comment")
    version, action, author, comment = (payload[key] for key in ("version", "action", "author", "comment"))
    if (type(version) is not int or not 0 <= version < 2**53 - 1 or action not in ("mark", "withdraw")
            or not isinstance(author, str) or not isinstance(comment, str)):
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_annotation", "Invalid annotation action, editor or version")
    author, comment = author.strip(), comment.strip()
    try:
        if (not 1 <= len(author.encode()) <= 120 or not 1 <= len(comment.encode()) <= 1500
                or any(ch in author for ch in "\r\n\0") or "\0" in comment):
            raise ValueError
    except ValueError as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_annotation", "Enter an editor and a reason within the length limits") from exc
    return version, {"action": action, "author": author, "comment": comment}


def update(store, attempt_id, payload):
    version, change = validate_change(payload)
    key = [PREFIX + attempt_id]
    with (store.root / ".known-failure.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = store.records()
        attempt = next((row for row in reversed(records)
                        if row["kind"] == "attempt" and identity("attempt", row["key"]) == attempt_id), None)
        if attempt is None:
            raise APIError(HTTPStatus.NOT_FOUND, "not_found", "The attempted test result is unavailable")
        if attempt["data"].get("status") != "failed":
            raise APIError(HTTPStatus.CONFLICT, "not_a_failure", "An annotation requires a recorded failing verdict")
        previous = next((row for row in reversed(records) if row["kind"] == "annotation" and row["key"] == key), None)
        current = previous["version"] if previous else 0
        if current == version + 1 and all(previous["data"].get(field) == value for field, value in change.items()):
            return {"version": current, **previous["data"]}
        if current != version:
            raise APIError(HTTPStatus.CONFLICT, "annotation_conflict", "The annotation changed. Reload before applying an edit.")
        known = change["action"] == "mark"
        if not known and (previous is None or not previous["data"]["known"]):
            raise APIError(HTTPStatus.CONFLICT, "annotation_inactive", "There is no active annotation to withdraw")
        data = {**change, "known": known, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        store.commit(f"{key[0]}:{current + 1}", [{"kind": "annotation", "key": key, "version": current + 1, "data": data}])
        return {"version": current + 1, **data}
