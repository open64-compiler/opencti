"""Register a reviewed local compile-only plan from a retained GCC C case."""

import argparse
import json
from pathlib import Path, PurePosixPath
import re

from .adapters.regression_suite import MANIFEST, assembly_checks
from .catalog import Catalog
from .native_catalog import resolve_plan
from .riscv_jobs import retained_descriptors
from .riscv_recipes import recipe
from .snapshots import Entry, pack
from .store import Store
from .worker_profiles import load_profile

SCAN = re.compile(r'dg-final \{ scan-assembler-times "([A-Za-z][A-Za-z0-9_.]{0,31})\\t" ([0-9]{1,4}) \}')
LIMIT = 1024 * 1024


def packet(retained, spec, profile):
    case = recipe(spec)["case"]
    filename = PurePosixPath(case["source"]).name
    if (not filename.endswith(".c") or spec["case"].get("action") != "compile" or case["coverage"] != "compile"
            or case["frontend_options"] or case["code_model"] or case["scalar_alignment"]
            or not re.fullmatch(r"-O[0-3]", case["optimization"])):
        raise ValueError("Local registration supports single-source C compile cases with standard pinned flags.")
    if (profile["march"], profile["abi"]) != (case["march"], case["abi"]):
        raise ValueError("The local build profile must match the retained target ISA and ABI.")
    source = retained.read_object(spec["source_sha256"], max_bytes=LIMIT)
    directives = re.findall(r"\{\s*(dg-[^\n]+)\s*\}\s*\*/", source.decode("utf-8"))
    if not isinstance(spec["case"].get("directives"), list):
        raise ValueError("The retained case must declare its GCC test directives.")
    retained_directives = spec["case"]["directives"]
    if [line.strip() for line in directives] != retained_directives \
            or len(re.findall(rb"\{\s*dg-", source)) != len(directives):
        raise ValueError("The captured source does not match the supported retained GCC directives.")
    if retained_directives.count("dg-do compile") != 1:
        raise ValueError("The retained case must declare a compile-only GCC test.")
    rules = []
    for directive in retained_directives:
        if directive == "dg-do compile":
            continue
        if directive == "dg-add-options riscv_a" and re.match(r"rv64[a-z]*[ag]", case["march"]):
            continue
        match = SCAN.fullmatch(directive)
        if match is None:
            raise ValueError(f"Local compile-only registration cannot preserve this GCC directive: {directive}")
        rules.append({"mnemonic": match[1], "count": int(match[2])})
    assembly_checks(rules)
    unit, name = spec["test"].rsplit("/", 1)
    level = case["optimization"][-1]
    manifest = {"schema": "opencti.regression-suite/v1", "unit": unit,
                "worker": {key: profile[key] for key in ("platform", "compiler")},
                "cases": {name: {"assembly": rules}}}
    return pack({
        "run.opt": Entry(0o644, f"export SELECTIONS={unit} TESTS={name} OPT_LEVEL={level}\n".encode()),
        MANIFEST: Entry(0o644, json.dumps(manifest, sort_keys=True).encode()),
        f"groups/{unit}/tmconfig": Entry(0o644, b"UNIT_DRIVER=regression.pl\n"),
        f"groups/{unit}/tmconfig.list": Entry(0o644, f"{name}: {filename}\n".encode()),
        f"groups/{unit}/Src/{filename}": Entry(0o644, source),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained-state-dir", type=Path, required=True, help="original read-only RISC-V results store")
    parser.add_argument("--state-dir", type=Path, required=True, help="results store for the new local plan")
    parser.add_argument("--test", required=True, help="exact retained filename or logical test ID")
    parser.add_argument("--image", required=True, help="pinned local Docker image ID")
    parser.add_argument("--compile-profile", type=Path, required=True)
    args = parser.parse_args()
    try:
        original = args.retained_state_dir.resolve(strict=True)
        destination = args.state_dir.resolve(strict=True)
        if original == destination or original in destination.parents or destination in original.parents:
            raise ValueError("Use separate retained and writable results stores.")
        retained = Store(original)
        store = Store(destination)
        profile = load_profile(args.compile_profile, "compile")
        _, history, _ = retained.verified_history()
        records = [record for entry, _ in history for record in entry["records"]]
        catalog = Catalog(retained, records=records)
        choices = [spec for spec in retained_descriptors(catalog).values()
                   if args.test in (spec["test"], spec["case"]["source"])
                   and (spec["case"]["march"], spec["case"]["abi"]) == (profile["march"], profile["abi"])]
        if len(choices) != 1:
            raise ValueError("Select one retained case matching the local ISA and ABI. Use its logical test ID if needed.")
        spec, = choices
        plan = resolve_plan(store, packet(retained, spec, profile), args.image, compile_profile=profile)
        print(json.dumps({"plan_id": plan["id"], "test": spec["test"], "source": spec["case"]["source"],
                          "scope": "compile-only", "retained_attempt": spec["original_attempt"]}, sort_keys=True))
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
