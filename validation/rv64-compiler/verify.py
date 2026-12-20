"""Check native dTM results against frozen scalar profiles and export the retained evidence."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shlex
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cti import dtm_provider
from cti.catalog import Catalog
from cti.store import Store, sha256
from cti.test_launcher import TestLauncher
from prepare import PRESET, PROFILES


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def text_section(data, abi):
    """Independently check the ELF identity, ABI and nonempty machine code."""
    require(data[:7] == b"\x7fELF\x02\x01\x01" and len(data) >= 64, "Expected little-endian ELF64")
    require(struct.unpack_from("<HHI", data, 16) == (1, 243, 1), "Expected ET_REL, EM_RISCV")
    flags, header_size = struct.unpack_from("<IH", data, 48)
    require(header_size == 64 and flags & 6 == {"lp64": 0, "lp64d": 4}[abi], "Incorrect ELF ABI")
    offset, = struct.unpack_from("<Q", data, 40)
    size, count, index = struct.unpack_from("<HHH", data, 58)
    require(size == 64 and index < count and offset + count * size <= len(data), "Bad section table")
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, offset + n * size) for n in range(count)]

    def contents(row):
        start, length = row[4:6]
        require(start + length <= len(data), "Truncated ELF section")
        return data[start:start + length]

    names = contents(sections[index])
    code = [contents(row) for row in sections if names.startswith(b".text\0", row[0])
            and row[1] == 1 and row[2] & 4]
    require(len(code) == 1 and code[0], "Missing or ambiguous executable .text")
    return hex(flags), code[0]


def verify_commands(files, profile, spec, source):
    recipe = json.loads(files["recipe.json"])
    observed = json.loads(files["observation.json"])
    phase, = observed["phases"]
    expected, = recipe["phases"]
    steps = phase["steps"]
    require(phase["phase"] == "compile" and observed["verdict"] == "passed"
            and [s["argv"] for s in steps] == expected["argv"]
            and all(s["returncode"] == 0 and not s["timed_out"] and not s["signal"] for s in steps),
            "Recipe and observed compile steps disagree")
    march, abi, root = profile["march"], profile["abi"], profile["sysroot"]
    target = [f"-march={march}", f"-mabi={abi}"]
    modes = ["-c", "-S"] if spec["instructions"] else ["-c"]
    require(len(steps) == (3 if spec["instructions"] else 1), "Unexpected step count")
    for step, mode in zip(steps, modes):
        argv = step["argv"]
        prefix = [profile["compiler"], *target, "--sysroot=" + root, *spec["flags"], "-O0", mode]
        require(argv[:len(prefix)] == prefix and source in argv, "Wrong wrapper invocation")
        lines = files[step["stderr"]].decode().splitlines()

        def command(prefix):
            matches = [shlex.split(line) for line in lines if line.startswith(prefix)]
            require(len(matches) == 1, f"Expected one trace line for {prefix}")
            return matches[0]

        driver = command("Open64 driver: ")[2:]
        frontend = command("/opt/open64-rv/bin/mapclang ")
        backend = command("/opt/open64-rv/phase/be ")
        includes = [v for v in argv if v.startswith("-I")]
        require(driver[0] == "/opt/open64-rv/bin/opencc" and includes
                and all(v in driver for v in [*target, "-clang", "-S", "-O0", *spec["flags"], *includes]),
                "Incomplete driver settings")
        require(all(v in frontend for v in ["-O0", *spec["flags"], *includes])
                and frontend[frontend.index("-target-abi") + 1] == abi
                and frontend[frontend.index("-isysroot") + 1] == root
                and all("+" + ext in frontend for ext in march.split("_")[1:]),
                "Frontend lost compiler options")
        require("-O0" in backend and any(v.startswith(f"-TARG:isa={march}:abi={abi}:") for v in backend)
                and ("-fpic" not in spec["flags"] or "-TENV:PIC" in backend), "Wrong backend target")
        if mode == "-c":
            assembler = command("Open64 assembler: ")[2:]
            require(assembler[0] == "/usr/bin/clang-19"
                    and all(v in assembler for v in ["--target=riscv64-unknown-linux-gnu", "-fintegrated-as",
                                                     *target, "--sysroot=" + root, "-c", driver[-1]]),
                    "Assembler target or input differs")
        else:
            require(not any(line.startswith("Open64 assembler: ") for line in lines), "Assembler ran for -S")
    return [s["argv"] for s in steps[:len(modes)]]


def verify(folder, frozen, export):
    inventory = json.loads((frozen / "campaign/inventory.json").read_bytes())
    references = json.loads((frozen / "qualified/results.json").read_bytes())
    specs = json.loads(PROFILES.read_bytes())
    prepared = json.loads((folder / "plans.json").read_bytes())
    image, arch, revision = (folder / "image.info").read_text().split()
    require(arch == "arm64" and image == prepared["image_id"] != inventory["image_id"]
            and revision == inventory["revision"], "Wrong compiler revision or qualified image")
    binaries = {line.split()[1]: line.split()[0] for line in (folder / "binaries.sha256").read_text().splitlines()}
    require(binaries["/usr/local/bin/open64-rvcc"] == sha256((PROFILES.parents[2] / "tools/open64-rvcc").read_bytes()),
            "Worker wrapper differs from this checkout")
    store = Store(folder / "results")
    head, _, objects = store.verified_history()
    catalog = Catalog(store)
    (ticket, launch), = TestLauncher.tickets(catalog.records)
    attempts = catalog.items["attempt"]
    require(len(catalog.items["run"]) == len(attempts) == len(launch["jobs"]) == len(prepared["plans"]) == len(specs) == 7
            and {p["source"] for p in prepared["plans"]} == specs.keys()
            and launch["selection"]["preset"] == PRESET, "Unexpected qualification cohort")
    rows = []
    for item in prepared["plans"]:
        name = item["source"]
        source = Path(name).name
        stem = Path(name).stem
        spec = specs[name]
        key, = item["cases"]
        original = inventory["cases"][key]
        require(original["source"] == name and original["status"] == "passed"
                and original["inputs_sha256"] == item["inputs_sha256"], "Different GCC reference")
        ref, = [r for r in references if r["case"] == name]
        target = spec["march"] + "/" + spec["abi"]
        require(ref["ok"] and ref["sha256"] == spec["sha256"] and ref["profile"] == target
                and ref["flags"].split() == spec["flags"] and ref.get("instructions", {}) == spec["instructions"],
                f"{source} differs from the saved profile")
        attempt, = [a for a in attempts.values() if a["test"] == key]
        identifier = attempt["id"]
        run = catalog.items["run"][attempt["run_id"]]
        require(run["state"] == "completed" and run["target_id"] == dtm_provider.TARGET
                and run["worker_image"] == image and attempt["test_scope"] == "compile-only"
                and attempt["status"] == "passed" and attempt["raw_tag"] == "SuccessExec"
                and attempt["target"] == target, f"{source} did not pass on the qualified worker")
        job, = [j for j in launch["jobs"] if j["run_id"] == run["id"]]
        spool = folder / "spool" / ("job-" + dtm_provider.scheduler_ticket(job))
        event = json.loads((spool / "status.json").read_bytes())
        require(event["state"] == "done" and event["run_id"] == run["id"] and event["task"]
                and json.loads((spool / "done.json").read_bytes()) == {"run_id": run["id"]}, "Missing dTM receipt")
        manifest = catalog.manifests[identifier]
        _, replay, roles = catalog.portable[identifier]
        plan = json.loads(store.read_object(roles["plan.json"]))
        require(manifest["state"] == "verified" and plan["launch_parent_plan"] == item["plan"]
                and plan["image_id"] == image and plan["inputs_sha256"] == item["inputs_sha256"]
                and plan["compile_profile"] == item["profile"] and replay["image_id"] == image
                and roles["inputs.tar"] == replay["inputs_sha256"] == item["inputs_sha256"], "Wrong replay packet")
        files = {e["path"]: store.read_object(e["sha256"]) for e in manifest["entries"]}
        require(sha256(files[source]) == spec["sha256"] and files[stem + ".B"], "Missing source or WHIRL")
        commands = verify_commands(files, plan["compile_profile"], spec, source)
        obj, assembly = files[stem + ".o"], files[stem + ".s"]
        flags, code = text_section(obj, spec["abi"])
        previous = (frozen / "qualified" / source / "probe.o").read_bytes()
        require(sha256(previous) == ref["object_sha256"] and text_section(previous, spec["abi"]) == (flags, code),
                f"{source} code differs from the original qualified object")
        counts = Counter(line.split()[0] for line in assembly.decode().splitlines() if line.strip())
        require(assembly and all(counts[k] == v for k, v in spec["instructions"].items()), "Wrong assembly counts")
        if export:
            dest = export / source
            dest.mkdir(mode=0o700)
            for filename, content in files.items():
                require(Path(filename).name == filename and filename != "..", "Unexpected artifact path")
                (dest / filename).write_bytes(content)
        rows.append({"source": name, "target": target, "status": attempt["status"], "elf_flags": flags,
                     "instructions": {k: counts[k] for k in spec["instructions"]}, "commands": commands,
                     "source_sha256": spec["sha256"], "inputs_sha256": roles["inputs.tar"],
                     "assembly_sha256": sha256(assembly), "object_sha256": sha256(obj), "text_sha256": sha256(code),
                     "run_id": run["id"], "attempt_id": identifier, "task": event["task"]})
    return {"revision": revision, "gcc_index_sha256": inventory["baseline_index_sha256"], "original_image": inventory["image_id"], "worker_image": image,
            "binaries": binaries, "preset": PRESET, "submission": ticket, "store_head": head["digest"],
            "verified_objects": len(objects), "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--export", type=Path, help="New private directory for copies of the retained files")
    args = parser.parse_args()
    if args.export:
        args.export.mkdir(mode=0o700)
    print(json.dumps(verify(args.run.resolve(), args.frozen.resolve(), args.export), indent=2))
