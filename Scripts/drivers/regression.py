#!/usr/bin/env python3
"""Run Classic regression cases from a TM.py -d manifest using Python phases."""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HOME))


def rewrite_manifest(recipe, manifest, groups):
    prefix = (manifest.get("cti_groups") or "").rstrip("/")
    if not prefix:
        return recipe
    def remap(value):
        text = str(value)
        if text.startswith(prefix + "/"):
            return str(Path(groups) / text[len(prefix) + 1:])
        return text
    recipe["files"] = [[remap(source), destination] for source, destination in recipe.get("files", [])]
    recipe["baseline"] = {destination: remap(source) if source else source
                          for destination, source in recipe.get("baseline", {}).items()}
    return recipe


def copy_tree(source, destination):
    if not source.is_dir():
        return
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.rglob("*"):
        relative = item.relative_to(source)
        target = destination / relative
        if item.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(os.readlink(item))
        elif item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-unit", required=True)
    args = parser.parse_args()
    env = dict(os.environ)
    saved = Path(env["SAVED_TEST_WORK_DIR"])
    manifest = json.loads((saved / "py-recipes.json").read_text(encoding="utf-8"))
    tests = manifest.get("units", {}).get(args.unit)
    if tests is None:
        raise ValueError(f"Unit {args.unit} is not in the TM.py -d manifest")
    enum_path = env.get("CTI_ENUMFILE")
    if enum_path:
        with open(enum_path, "a", encoding="utf-8") as out:
            for test in tests:
                out.write(test["id"] + "\n")
        return 0
    scratch_root = Path(env["TEST_WORK_DIR"])
    result_file = Path(env["CTI_MSGS_FILE"])
    result_file.parent.mkdir(parents=True, exist_ok=True)
    groups = Path(env["CTI_GROUPS"])
    import cti.phase_worker as phase
    for test in tests:
        base = Path(tempfile.mkdtemp(prefix="cti-py-case-"))
        try:
            (base / "in").mkdir()
            (base / "out").mkdir()
            (base / "work").mkdir()
            (base / "input").mkdir()
            recipe = rewrite_manifest(json.loads(json.dumps(test["recipe"])), manifest, groups)
            (base / "in" / "recipe.json").write_bytes(
                json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            phase.IN = base / "in"
            phase.OUT = base / "out"
            phase.INPUT = base / "input"
            phase.WORK = base / "work"
            phase.main(live_progress=False)
            report = json.loads((base / "out" / "result.json").read_text(encoding="utf-8"))
            verdict = report.get("verdict")
            if verdict == "passed":
                tag = "SuccessExec"
            elif verdict == "cancelled":
                tag = "Cancelled"
            elif verdict == "failed":
                tag = report.get("tag") or "DriverInternalError"
            else:
                tag = report.get("tag") or "Incomplete"
            copy_tree(base / "work" / args.unit, scratch_root / args.unit)
            unit_work = scratch_root / args.unit
            unit_work.mkdir(parents=True, exist_ok=True)
            (unit_work / (Path(test["name"]).stem + ".result")).write_text(tag + "\n", encoding="utf-8")
            with result_file.open("a", encoding="utf-8") as out:
                out.write(f"{test['id']} {tag}\n")
        finally:
            shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
