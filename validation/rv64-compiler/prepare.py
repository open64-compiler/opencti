"""Pin only the seven qualified RV64 cases in a fresh native OpenCTI store."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cti import dtm_provider, projection
from cti.adapters.native_recipe import build_recipe
from cti.adapters.regression_suite import assembly_checks
from cti.backends.docker import IMAGE_ID
from cti.native_catalog import pin_plan, retained_plan
from cti.snapshots import archive_entries
from cti.store import Store, sha256
from cti.worker_profiles import cross_build


PROFILE = "open64-o0-qualified"
PRESET = "Compile only · " + PROFILE
PROFILES = Path(__file__).with_name("profiles.json")


def qualify(source, records, inventory, key, parent_id, spec, image):
    case = inventory["cases"][key]
    name = case["source"]
    plan = retained_plan(source, parent_id, records)
    del plan["id"]
    if (not dtm_provider.eligible(plan) or plan["image_id"] != inventory["image_id"]
            or plan["inputs_sha256"] != case["inputs_sha256"] or case["optimization"] != "-O0"):
        raise ValueError(f"{name}: expected the retained dTM compile plan and original input packet")

    # Select by logical ID. A .case descriptor and its .c source can have different names.
    matches = [t for t in plan["tests"] if t["id"] == key]
    if len(matches) != 1:
        raise ValueError(f"{name}: ambiguous or missing test in retained plan")
    test = matches[0]
    if (not test.get("compile_only") or test.get("regression_extension") or len(test["sources"]) != 1
            or test["options"]["OPT_LEVEL"]["value"] != "0"):
        raise ValueError(f"{name}: expected a plain single-source -O0 compile-only test")
    packet = source.read_object(plan["inputs_sha256"])
    entries = archive_entries(packet, allow_links=True)
    item = test["sources"][0]
    contents = entries[item["path"]].data
    if (item["frontend"] != "CC" or Path(item["path"]).name != Path(name).name or contents is None
            or sha256(contents) != spec["sha256"] or item["sha256"] != spec["sha256"]):
        raise ValueError(f"{name}: retained source differs from the qualified source")

    profile = cross_build({**plan["compile_profile"], "name": PROFILE, "march": spec["march"], "abi": spec["abi"]})
    compiler = "/usr/local/bin/open64-rvcc"
    if (profile["compiler"] != compiler or plan["regression_worker"]["compiler"] != compiler
            or test["options"]["CC"]["value"] != compiler):
        raise ValueError(f"{name}: the retained plan must use the Open64 RV64 adapter")
    flags = [f"-march={profile['march']}", f"-mabi={profile['abi']}", f"--sysroot={profile['sysroot']}"]
    flags.extend(spec["flags"])
    test["options"]["CC_OPTIONS"] = {"value": " ".join(flags), "origin": PROFILE}
    if spec["instructions"]:
        checks = [{"mnemonic": op, "count": count} for op, count in spec["instructions"].items()]
        assembly_checks(checks)
        test["regression_extension"] = {"assembly": checks}

    # TestLauncher binds by (test, provider, image, preset). A packet can supply
    # multiple cases with different ISAs, so publish one test per plan.
    plan.update(image_id=image, compile_profile=profile, tests=[test], units=[test["unit"]])
    plan["selection"]["TESTS"] = {"value": test["name"], "origin": PROFILE}
    recipe = build_recipe(test, entries, native_only=True)
    if [phase["name"] for phase in recipe["phases"]] != ["compile"]:
        raise ValueError(f"{name}: unexpected non-compile phase")
    commands = recipe["phases"][0]["argv"]
    for command in commands[:2 if spec["instructions"] else 1]:
        expected = [compiler, *flags, "-O0"]
        if command[:len(expected)] != expected or command.count("-O0") != 1:
            raise ValueError(f"{name}: the recipe lost the pinned compiler settings")
    return packet, plan


def prepare(previous, destination, image):
    previous = previous.resolve(strict=True)
    if destination.exists() or destination.is_symlink() or previous in destination.resolve().parents:
        raise ValueError("Choose a new state directory outside the original campaign")
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("Provide the full local Docker image ID (sha256:...)")
    inventory = json.loads((previous / "inventory.json").read_bytes())
    if image == inventory["image_id"]:
        raise ValueError("Use a separate worker image with the qualified wrapper")
    specs = json.loads(PROFILES.read_bytes())
    source = Store(previous / "results")
    with closing(sqlite3.connect(source.database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        records = projection.snapshot(db)

    selected = {}
    for job in inventory["jobs"]:
        for key in job["cases"]:
            name = inventory["cases"][key]["source"]
            if name in specs:
                if name in selected:
                    raise ValueError(f"{name}: multiple matches in the original campaign")
                selected[name] = key, job["plan"]
    missing = specs.keys() - selected.keys()
    if missing:
        raise ValueError("Missing qualified cases: " + ", ".join(sorted(missing)))

    # Validate every binding and digest before creating the new store.
    staged = []
    for name, spec in specs.items():
        key, parent_id = selected[name]
        packet, plan = qualify(source, records, inventory, key, parent_id, spec, image)
        staged.append((name, key, parent_id, packet, plan))

    store = Store.create(destination)
    jobs = []
    for number, (name, key, parent_id, packet, plan) in enumerate(staged, 1):
        pinned = pin_plan(store, packet, plan)
        spec = specs[name]
        jobs.append({"job": f"{number:03d}", "plan": pinned["id"], "previous_plan": parent_id,
                     "compiler": image, "inputs_sha256": plan["inputs_sha256"], "cases": [key],
                     "preset": PRESET, "profile": plan["compile_profile"], "source": name,
                     "source_sha256": spec["sha256"], "flags": spec["flags"], "instructions": spec["instructions"]})
    return {"image_id": image, "preset": PRESET, "plans": jobs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path, help="Retained campaign with inventory.json and results/")
    parser.add_argument("--state-dir", required=True, type=Path, help="New OpenCTI store for the qualified plans")
    parser.add_argument("--image", required=True, help="Pinned worker image ID containing the qualified adapter")
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.previous, args.state_dir, args.image), indent=2))
    except (KeyError, OSError, TypeError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
