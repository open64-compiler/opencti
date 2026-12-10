"""Prepare an isolated Git baseline generation from verified Classic and native evidence."""

import base64
import json
from pathlib import PurePosixPath
from tarfile import TarError

from .adoption import MAX_FILE, checked_path, conflict, invalid
from .api import APIError
from .classic_details import artifact_bytes
from .harness_result import verify_return
from .ingest import BINARY_LIMIT
from .store import sha256


def review_text(request):
    if set(request) != {"reviewer", "reason"}:
        invalid("Enter a reviewer and a reason for baseline promotion.")
    values = []
    for field, limit in (("reviewer", 100), ("reason", 500)):
        value = request[field]
        if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
                or any(not char.isprintable() for char in value.strip())):
            invalid(f"Use 1–{limit} printable characters for the {field}.")
        values.append(value.strip())
    return values


def comparison_output(store, rows, attempt, native, unit, stem, baseline):
    """Read the compared file from the acknowledged, digest-bound native return."""
    key, saved = attempt["key"], attempt["data"]
    manifest = next(row["data"] for row in reversed(rows) if row["kind"] == "manifest" and row["key"] == key)
    if manifest.get("state") != "verified":
        raise ValueError("Expected a verified native artifact manifest")
    artifacts = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
    pin = next(row["data"] for row in reversed(rows)
               if row["kind"] == "pin" and row["key"] == ["native-retention:" + native])
    if pin["sha256"] != saved["native_plan_id"] or pin["roles"]["expected.out"] != sha256(baseline):
        raise ValueError("Retained native baseline differs from its pin")
    recipe_digest = saved["native_dispatch"]["recipe_sha256"]
    if artifacts["recipe.json"] != recipe_digest:
        raise ValueError("Retained recipe differs from the dispatched recipe")
    recipe = json.loads(store.read_object(recipe_digest, max_bytes=BINARY_LIMIT))
    phases = recipe["phases"]
    name = stem + ".out"
    master = name + ".master"
    command = ["/bin/bash", "-c", 'LC_ALL=C /usr/bin/diff -w -- "$1" "$2" > "$1.diff"',
               "opencti-diff", name, master]
    if (recipe["unit"] != unit or recipe["stem"] != stem or [phase["name"] for phase in phases]
            != ["compile", "link", "run", "compare"] or phases[2].get("output") != name
            or recipe.get("baseline") != {master: saved["native_replay"]["baseline_path"]}
            or phases[-1].get("mode") != "exit_compare" or phases[-1]["argv"] != [command]):
        conflict("classic_promotion_comparator", "Promotion requires a standard unfiltered native output comparison.")
    observation = store.read_object(artifacts["observation.json"], max_bytes=BINARY_LIMIT)
    archive = store.read_object(pin["roles"]["results.tar"], max_bytes=BINARY_LIMIT)
    report, files = verify_return(recipe, recipe_digest, observation, archive)
    if (report != saved["native_result"] or report["verdict"] != "failed" or report["tag"] != "DiffPgmOut"
            or len(report["phases"]) != len(phases)
            or report["phases"][2]["steps"][-1]["returncode"] != 0
            or report["phases"][-1]["steps"][-1]["returncode"] != 1
            or files[master] != baseline):
        raise ValueError("The saved native return does not confirm an output-only mismatch")
    candidate = files[name]
    if artifacts[name] != sha256(candidate) or candidate == baseline:
        raise ValueError("The captured native comparison input could not be verified")
    return name, candidate


class ClassicPromotion:
    def __init__(self, reruns, adoption):
        self.reruns = reruns
        self.adoption = adoption

    def preview(self, schedule, case, pack, record, request):
        reviewer, reason = review_text(request)
        native = self.reruns.attempts.get((schedule, case))
        if native is None:
            raise APIError(404, "classic_promotion_unlinked", "Register a corresponding retained native attempt first.")
        store = self.reruns.store
        try:
            rows = store.records()
            attempt, test, entries, baseline = self.reruns.verify(pack, record, native, rows)
            unit, filename = test["id"].rsplit("/", 1)
            stem = PurePosixPath(filename).stem
            source_path = test["sources"][0]["path"]
            master_path = attempt["data"]["native_replay"]["baseline_path"]
            if (not unit.startswith("Regression/") or test["unit"] != unit
                    or source_path != f"groups/{unit}/Src/{filename}"
                    or master_path != f"groups/{unit}/Masters/{stem}.out"
                    or any(entries[path].link is not None for path in (source_path, master_path))):
                conflict("classic_promotion_master", "Promotion requires a regular per-test Git output master in Masters/.")
            name, candidate = comparison_output(store, rows, attempt, native, unit, stem, baseline)
            matches = [item for item in record["artifacts"] if item["role"] == "working"
                       and item["name"] == name and item["status"] == "saved"]
            if len(matches) != 1 or artifact_bytes(pack, matches[0]) != candidate:
                conflict("classic_promotion_actual", "The saved Classic comparison output is missing or differs from the native output.")
            if len(candidate) > MAX_FILE:
                conflict("classic_promotion_size", "The candidate baseline exceeds the Git review size limit.")
        except APIError:
            raise
        except (AttributeError, IndexError, KeyError, OSError, RecursionError, StopIteration, TarError, TypeError, ValueError) as exc:
            raise APIError(409, "classic_promotion_evidence",
                           "Verify the linked failure, source, baseline, and retained native comparison evidence.") from exc

        source = entries[source_path]
        before_sha256 = sha256(baseline)
        provenance = {"schedule": schedule, "case": case, "native_attempt": native, "test": test["id"],
                      "before_sha256": before_sha256, "candidate_sha256": sha256(candidate),
                      "source_path": str(checked_path("cti_" + source_path)),
                      "source_before": {"sha256": sha256(source.data), "mode": 0o755 if source.mode & 0o100 else 0o644},
                      "reviewer": reviewer, "reason": reason}
        draft = {"backend": "git", "family": "regression", "unit": unit, "base_revision": self.adoption.head(),
                 "changes": [{"role": "master", "path": "cti_" + master_path, "before_sha256": before_sha256,
                              "mode": 0o755 if entries[master_path].mode & 0o100 else 0o644,
                              "content_base64": base64.b64encode(candidate).decode("ascii")}]}
        return self.adoption.prepare(draft, promotion=provenance)
