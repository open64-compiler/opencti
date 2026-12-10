"""Worker-owned RISC-V recipes and the selection references allowed over SSH."""

import argparse
import os
from pathlib import Path
import re
import sys

from .adoption import private_json
from .records import canonical, digest_value
from .riscv_import import profile_fields, relative
from .store import Store, sha256

SCHEMA = "opencti.riscv-recipes/v1"
CASE_FIELDS = ("source", "coverage", "march", "abi", "optimization",
               "frontend_options", "code_model", "scalar_alignment")
IDENTITY_FIELDS = {"test", "profile", "original_attempt", "recipe_sha256"}
LEGACY_FIELDS = {"test", "profile", "original_attempt", "source_sha256", "case"}
FRONTEND_OPTIONS = {
    "-ansi", "-ffreestanding", "-fno-builtin", "-fsigned-char", "-funsigned-char",
    "-fpic", "-fPIC", "-fno-pic", "-fno-PIC", "-misa-spec=2.2", "-misa-spec=20191213",
}
MACRO = re.compile(r"(?:-D[A-Za-z_]\w*(?:\([^()\r\n]*\))?(?:=[ -~]*)?|-U[A-Za-z_]\w*)", re.ASCII)
STANDARD = re.compile(r"-std=[a-zA-Z0-9+_.-]{1,32}")


def profile_id(case):
    return "riscv-" + sha256(canonical(profile_fields(case)))[:20]


def recipe(item):
    """Extract only inputs used by the approved GCC screen runner."""
    if not isinstance(item.get("case"), dict):
        raise ValueError("Expected a registered recipe case.")
    case = {name: item["case"].get(name) for name in CASE_FIELDS}
    if any(not isinstance(case[name], str) or not 1 <= len(case[name]) <= 256
           or not case[name].isascii() or any(ord(char) < 32 for char in case[name])
           for name in CASE_FIELDS[:5]):
        raise ValueError("Invalid scalar recipe fields.")
    relative(case["source"])
    options = case["frontend_options"]
    if (not isinstance(options, list) or len(options) > 64 or
            any(not isinstance(flag, str) or len(flag) > 256 or
                not (flag in FRONTEND_OPTIONS or MACRO.fullmatch(flag) or STANDARD.fullmatch(flag))
                for flag in options)):
        raise ValueError("Recipe contains unsupported frontend options.")
    if case["code_model"] not in (None, "-mcmodel=medlow"):
        raise ValueError("Recipe contains an unsupported code model.")
    if case["scalar_alignment"] not in (None, "-mstrict-align", "-mno-strict-align"):
        raise ValueError("Recipe contains an unsupported alignment option.")
    test = item["test"]
    if not isinstance(test, str) or not 1 <= len(test) <= 512 or any(ord(char) < 32 for char in test):
        raise ValueError("Invalid registered test ID.")
    profile = profile_id(case)
    if item["profile"] != profile:
        raise ValueError("Recipe profile does not match its declared coverage, ISA, ABI and optimization.")
    return {"test": test, "profile": profile, "source_sha256": digest_value(item["source_sha256"]), "case": case}


def reference(item):
    return {"test": item["test"], "profile": item["profile"],
            "original_attempt": digest_value(item["original_attempt"]),
            "recipe_sha256": sha256(canonical(recipe(item)))}


def validate_selection(item):
    if not isinstance(item, dict) or set(item) not in (IDENTITY_FIELDS, LEGACY_FIELDS):
        raise ValueError("Select a registered test, profile and recipe identity.")
    if set(item) == LEGACY_FIELDS:
        return reference(item)
    test, profile = item["test"], item["profile"]
    if (not isinstance(test, str) or not 1 <= len(test) <= 512 or any(ord(char) < 32 for char in test)
            or not isinstance(profile, str) or not re.fullmatch(r"riscv-[a-f0-9]{20}", profile)):
        raise ValueError("Invalid test or profile identity.")
    digest_value(item["original_attempt"])
    digest_value(item["recipe_sha256"])
    return item


def load_recipes(config):
    if not config.get("recipes"):
        raise ValueError("Worker has no approved recipe registry. Install a reviewed registry and check again.")
    path = Path(config["recipes"])
    if path.lstat().st_uid != os.geteuid():
        raise ValueError("The worker account must own the private recipe registry.")
    data = private_json(path, 16 * 1024 * 1024)
    if not isinstance(data, dict) or set(data) != {"schema", "recipes"} or data["schema"] != SCHEMA:
        raise ValueError("Invalid worker recipe registry.")
    entries = data["recipes"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20000:
        raise ValueError("Expected 1–20000 approved worker recipes.")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"test", "profile", "source_sha256", "case"}:
            raise ValueError("Invalid worker registry entry.")
        if not isinstance(entry["case"], dict):
            raise ValueError("Invalid worker registry case.")
        item = recipe(entry)
        if entry != item:
            raise ValueError("Worker registry contains unexpected recipe fields.")
        result[item["test"], item["profile"], sha256(canonical(item))] = item
    return result


def resolve_recipe(registry, item):
    ref = validate_selection(item)
    key = ref["test"], ref["profile"], ref["recipe_sha256"]
    if key not in registry:
        raise ValueError("Recipe is not approved on this worker. Review and install the matching registry.")
    approved = registry[key]
    return {**approved, "original_attempt": ref["original_attempt"]}


def main():
    from .riscv_jobs import RiscvJobs

    parser = argparse.ArgumentParser(description="Export a candidate RISC-V worker registry for operator review.")
    parser.add_argument("--state-dir", required=True, type=Path, help="retained RISC-V results store")
    args = parser.parse_args()
    try:
        store = Store(args.state_dir)
        recipes = [recipe(item) for item in RiscvJobs(store, [store]).descriptors().values()
                   if item["source_sha256"]]
        if not recipes:
            raise ValueError("No retained recipes have source snapshots.")
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write(canonical({"schema": SCHEMA, "recipes": recipes}) + b"\n")


if __name__ == "__main__":
    main()
