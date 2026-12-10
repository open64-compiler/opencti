"""Verify the return from a phased harness independently of its worker."""

import json

from .ingest import BINARY_LIMIT, archive_files
from .store import sha256
from .snapshots import work_links

VERDICTS = {"passed", "failed", "incomplete", "cancelled"}


def verify_return(recipe, digest, result, archive, *, cooperative_cancellation=False, max_bytes=BINARY_LIMIT):
    """Bind the phase observation and evidence to the exact dispatched recipe."""
    report = json.loads(result)
    verdicts = VERDICTS if cooperative_cancellation else VERDICTS - {"cancelled"}
    if not isinstance(report, dict):
        raise ValueError("unverified worker result")
    verdict = report.get("verdict")
    if (report.get("recipe_sha256") != digest or report.get("archive_sha256") != sha256(archive)
            or not archive.endswith(bytes(1024)) or not isinstance(verdict, str) or verdict not in verdicts):
        raise ValueError("unverified worker result")
    returned = archive_files(archive, work_links(archive), max_bytes=max_bytes)
    phases = report["phases"]
    dispatched = [phase for phase in recipe["phases"] if phase["argv"]]
    expected = [phase["name"] for phase in dispatched]
    if (not isinstance(phases, list) or any(not isinstance(phase, dict) for phase in phases)
            or [phase.get("phase") for phase in phases] != expected[:len(phases)]
            or (report["verdict"] == "passed" and len(phases) != len(expected)
                and (not phases or phases[-1]["disposition"] != "expected_rejection"))):
        raise ValueError("unexpected phase sequence")
    for phase, spec in zip(phases, dispatched):
        elapsed = phase.get("elapsed_ms")
        if "elapsed_ms" in phase and (type(elapsed) is not int or elapsed < 0):
            raise ValueError("invalid elapsed phase duration")
        steps = phase.get("steps")
        if (not isinstance(steps, list) or not steps or len(steps) > len(spec["argv"])
                or any(not isinstance(step, dict) for step in steps)
                or [step.get("argv") for step in steps] != spec["argv"][:len(steps)]):
            raise ValueError("worker return contains commands outside the dispatched phase")
    prefix = f'work/{recipe["unit"]}/'
    files = {name.removeprefix(prefix): data for name, data in returned.items() if name.startswith(prefix)}
    for phase in phases:
        crash = phase.get("crash")
        if crash and "artifact" in crash:
            name = crash["artifact"]
            core = files.get(name) if isinstance(name, str) else None
            if (not core or len(core) != crash.get("size") or len(core) > recipe.get("core_bytes", 0)
                    or not core.startswith(bytes.fromhex("7f454c46"))):
                raise ValueError("worker returned an unverified compiler core")
    return report, files
