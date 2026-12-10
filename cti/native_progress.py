"""Validate local worker progress and project it separately from collected results."""

import json

from .snapshots import read_regular

PROGRESS_LIMIT = 64 * 1024
OUTCOMES = {"continue", "failed", "incomplete", "cancelled", "expected_rejection"}


def worker_events(path, recipe_digest, phases, previous):
    """Read a monotonic prefix of start/finish pairs from the dispatched recipe."""
    try:
        snapshot = json.loads(read_regular(path, PROGRESS_LIMIT))
    except (OSError, ValueError, RecursionError):
        return previous
    if (not isinstance(snapshot, dict) or set(snapshot) != {"recipe_sha256", "events"}
            or snapshot["recipe_sha256"] != recipe_digest):
        return previous
    events = snapshot["events"]
    if (not isinstance(events, list) or len(events) > 2 * len(phases)
            or len(events) <= len(previous) or events[:len(previous)] != previous):
        return previous
    for index, event in enumerate(events):
        if (not isinstance(event, dict) or set(event) != {"phase", "state"}
                or event["phase"] != phases[index // 2] or not isinstance(event["state"], str)):
            return previous
        if index % 2 == 0:
            if event["state"] != "running" or (index and events[index - 1]["state"] != "continue"):
                return previous
        elif event["state"] not in OUTCOMES:
            return previous
    return events


def present_progress(saved, observed, *, status):
    terminal = status in {"passed", "failed", "incomplete", "cancelled"}
    names = saved["phases"] if saved else [item["phase"] for item in observed]
    live = {event["phase"]: event["state"] for event in saved["events"]} if saved else {}
    collected = {item["phase"]: item.get("outcome") or "unknown" for item in observed}
    phases = []
    for name in names:
        collected_state = collected.get(name)
        state = collected_state or live.get(name, "queued")
        if terminal and collected_state is None:
            if state == "queued":
                state = "not_run" if status in {"passed", "failed"} else "unobserved"
            elif state == "running":
                state = "interrupted"
            else:
                state = "unverified"
        phases.append({"phase": name, "state": "passed" if state == "continue" else state})
    return phases
