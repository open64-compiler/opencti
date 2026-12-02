"""Qualify Open64 DSL phases through the normal native harness and replay APIs."""

import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection
import os
from urllib.parse import urlsplit
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.adapters import native_dsl
from cti.adapters.regression_catalog import ResolutionError
from cti.backends.docker import WorkerError
from cti.catalog import Catalog
from cti.ingest import Evidence, PHASE0, archive_files, import_phase0
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, canonical, sha256
from validation.phase1.acceptance import read_json, service
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke
from validation.phase3.check_p3_02 import write

MODEL = "osprey/torch2whirl/python/tests/models/absorbed_mla.py"
HOST = "osprey/be/lno/tests"
CHECKS = """\
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
missing = [word for word in sys.argv[2:] if word not in text]
if missing:
    raise SystemExit('Missing IR or code evidence: ' + repr(missing))
"""
FRONTEND = b'''from absorbed_mla import make_fixture

def create_model():
    return make_fixture("short")[0]

def open64_sample_inputs():
    return make_fixture("short")[1]
'''
UNIT = "Open64"
BIN = native_dsl.TOOL_ROOT


def phase(name, commands, *outputs, **fields):
    return {"name": name, "commands": commands, "outputs": list(outputs), **fields}


def fixtures(gemm_source):
    evidence = Evidence(PHASE0 / "legacy/evidence/ft19-001")
    raw = evidence.read("bundles/inputs.tar.gz")
    originals = archive_files(raw)
    cases, entries = [], {}
    def add(name, inputs, phases, oracle=(), target="linux/amd64"):
        for file, content in inputs.items():
            entries[f"groups/DSL/{UNIT}/Src/{name}/{file}"] = Entry(0o644, content)
        case = {"name": name, "target": target, "inputs": sorted(inputs), "phases": phases}
        if oracle:
            case["oracle"] = list(oracle)
        cases.append(case)

    references = {}
    for name, data in originals.items():
        if name.startswith("reference/"):
            entries[f"dependencies/{name}"] = Entry(0o444, data)
            if name.endswith(".reference.json"):
                references[name] = json.loads(data)
    oracle = sorted(references)
    expected = references["reference/original.reference.json"]
    expected["values"][0][0] += 1.0
    changed = "negative/original.reference.json"
    entries["dependencies/" + changed] = Entry(0o444, canonical(expected))
    cases_data = sorted(Path(name).name.removesuffix(".reference.json") for name in oracle)
    model = originals["src/" + MODEL]
    inputs = {"model.py": FRONTEND, "absorbed_mla.py": model, "verify.py": CHECKS.encode(),
              "mla_oracle.py": (HERE / "mla_oracle.py").read_bytes(),
              "common_high_host.h": originals[f"src/{HOST}/common_high_host.h"],
              "run_common_high_review.py": originals[f"src/{HOST}/run_common_high_review.py"],
              "validate_mla_gpu.py": originals["src/osprey/be/vho/tests/validate_mla_gpu.py"]}
    compile_mla = [
        phase("frontend", [["torch2whirl", "model.py", "--entry", "forward", "--backend", "native", "--output", "model.B"]], "model.B"),
        phase("lower", [["tensor_kernel_lower", "prepare", "model.B", "recipe.json", "--verify", "3"],
                        ["tensor_kernel_lower", "high", "recipe.json", "before.B", "after.B", "freshly-lowered.json"]],
              "recipe.json", "before.B", "after.B", "freshly-lowered.json"),
        phase("inspect-ir", [["ir_b2a", "-st", "-src", "model.B", "source.ir.txt"],
                             ["ir_b2a", "-st", "-src", "after.B", "lowered.ir.txt"],
                             ["python3", "-B", "verify.py", "source.ir.txt", "AbsorbedMLA", "DSLMATMUL"],
                             ["python3", "-B", "verify.py", "lowered.ir.txt", "open64_common_high", "DO_LOOP", "common.matmul"]],
              "source.ir.txt", "lowered.ir.txt"),
        phase("codegen", [["whirl2c", "-TARG:abi=n64", "-O0", "-CLIST:dotc_file=short.c",
                            "-CLIST:doth_file=short.h", "-ft,emit.phase.t", "after.B"]], "short.c", "short.h"),
        phase("compile", [["cc", "-std=c99", "-O2", "-shared", "-fPIC", "-ffp-contract=off",
                            "-fno-fast-math", "-I" + BIN + "/include", "-include",
                            "common_high_host.h", "short.c", "-lm", "-o", "short.so"]], "short.so"),
    ]
    data_sample = "@dependency:reference/original.inputs.bin"
    good = "@dependency:reference/original.reference.json"
    bad = "@dependency:" + changed
    def msa(action, expect):
        return ["python3", "-B", "mla_oracle.py", action, data_sample, expect]

    add("mla-cpu", inputs, [*compile_mla, phase("run", [msa("run", good)], *(name + ".actual.bin" for name in cases_data)),
                            phase("compare", [msa("compare", good)], "comparisons.json")], oracle)
    add("numerical-mismatch", inputs, [*compile_mla, phase("run", [msa("run", bad)], "original.actual.bin"),
                                      phase("compare", [msa("compare", bad)], "comparisons.json")], [changed])
    invalid = {"invalid.py": b"def create_model(\n"}
    invalid_compile = [["openpy", "-run-build=/build", "-keep", "-O0", "-S", "invalid.py"]]
    add("expected-diagnostic", invalid, [phase("frontend", invalid_compile, diagnostic={"stderr_contains": "Python import/model load failed: '(' was never closed", "exit_code": 1})])
    add("diagnostic-mismatch", invalid, [phase("frontend", invalid_compile, diagnostic={"stderr_contains": "No such DSL diagnostic"})])
    profile = (gemm_source / "gemm-openpy/profile.json").read_bytes()
    binding = (gemm_source / "gemm-openpy/model.json").read_bytes()
    frontend = ["openpy", "-run-build=/build", "-keep", "-O3", "-S", "-show", "-Wb,-tr25", "-Wb,-tt25:1",
                "-Wb,-DSL:gpu_device=h20_96gb", "-Wb,-DSL:gpu_profile=profile.json",
                f"-Wb,-DSL:gpu_profile_sha256={sha256(profile)}", "-Wb,-DSL:gpu_profile_toolchain=fixture-toolchain-v1",
                "-Wb,-DSL:ai_opt_trace=on:cuda_legacy_emit=off:gemm_plan_search=joint:gemm_cost_model=relative:"
                "cuda_smem_layout_search=off:cuda_tma_prefetch=off:cuda_whirl_output=selected.B:gemm_hierarchy=on:"
                "gemm_hierarchy_checkpoint=retention", "-Wb,-DSL:h3_model=model.json",
                f"-Wb,-DSL:h3_model_sha256={sha256(binding)}", "pilot_gemm.py"]
    add("gemm-cuda", {"pilot_gemm.py": (gemm_source / "pilot_gemm.py").read_bytes(),
                     "profile.json": profile, "model.json": binding, "verify.py": CHECKS.encode()}, [
        phase("frontend", [frontend], "pilot_gemm.B", "selected.B", "pilot_gemm.t", timeout_seconds=60),
        phase("inspect-ir", [["ir_b2a", "-st", "-src", "pilot_gemm.B", "source.ir.txt"],
                             ["ir_b2a", "-st", "-src", "selected.B", "selected.ir.txt"],
                             ["python3", "-B", "verify.py", "pilot_gemm.t", "retained=1 selected_only=1"]],
              "source.ir.txt", "selected.ir.txt"),
        phase("codegen", [["whirl2c", "-cuda", "-TARG:abi=n64", "-O0", "-ft,emit.phase.t",
                            "-CLIST:dotc_file=selected.cu", "-CLIST:doth_file=selected.h", "selected.B"]], "selected.cu"),
        phase("compare", [["python3", "-B", "verify.py", "selected.cu", "H4 GEMM:", "b_retained_0"]])],
        target="cuda/sm_90")
    entries["dsl.json"] = Entry(0o644, canonical({"schema": native_dsl.SPEC, "unit": UNIT, "cases": cases}))
    return pack(entries), sha256(raw)


def attempts(store, run_key):
    return {row["key"][2].split("/")[-1]: row["data"] for row in store.records() if (
        row["kind"] == "attempt" and row["key"][1] == run_key and "native_result" in row["data"])}


def verify_attempts(store, result):
    expected = {"mla-cpu": "SuccessExec", "numerical-mismatch": "DiffPgmOut",
                "gemm-cuda": "SuccessExec", "expected-diagnostic": "SuccessExec", "diagnostic-mismatch": "DiagnosticMismatch"}
    actual = {row["test"].split("/")[-1]: row["tag"] for row in result["attempts"]}
    if actual != expected or result["totals"] != [5, 3, 2]:
        rows = attempts(store, result["run_key"])
        catalog = Catalog(store)
        for row in result["attempts"]:
            name = row["test"].split("/")[-1]
            if row["tag"] != expected.get(name) and name in rows:
                obs = rows[name]["native_result"]["phases"][-1]
                file = obs["steps"][-1]["stderr"]
                match = next((item for item in catalog.manifests[row["id"]]["entries"] if item["path"] == file), None)
                if match and match["sha256"]:
                    print(name, obs["phase"], store.read_object(match["sha256"]).decode(errors="replace")[-3000:], flush=True)
        raise RuntimeError(f"Unexpected DSL verdicts: {result}")
    rows = attempts(store, result["run_key"])
    require(rows["expected-diagnostic"]["expected_rejection"], "the intentional compiler rejection was lost")
    require(rows["gemm-cuda"]["target"] == "cuda/sm_90" and all(
        phase["phase"] != "run" for phase in rows["gemm-cuda"]["native_result"]["phases"]), "unqualified GPU run")
    historical = next(row["data"] for row in store.records() if row["kind"] == "attempt" and row["key"][1] == "FT19"
                      and row["data"].get("diagnostic_signal") == "SIGSEGV")
    require(historical["process_signal"] == "SIGILL", "historical diagnostic and actual signal changed")
    catalog = Catalog(store)
    reports = {}
    for name in ("mla-cpu", "numerical-mismatch"):
        aid = next(row["id"] for row in result["attempts"] if row["test"].endswith("/" + name))
        entry = next(item for item in catalog.manifests[aid]["entries"] if item["path"] == "comparisons.json")
        reports[name] = json.loads(store.read_object(entry["sha256"]))
    require(len(reports["mla-cpu"]) == 7 and all(row["status"] == "PASS" and row["rtol"] == 2e-5
                                             and row["atol"] == 2e-6 for row in reports["mla-cpu"]), str(reports))
    require([row["status"] for row in reports["numerical-mismatch"]] == ["FAIL"], str(reports))
    return reports


def smoke_cases(store, packet, image, output):
    archive = output / "original-inputs.tar"
    archive.write_bytes(packet)
    plan = resolve_plan(store, packet, image)
    prepare(store, plan["id"], "phase4-open64")
    result = execute(store, "phase4-open64")
    write(output / "native-verdicts.json", result)
    reports = verify_attempts(store, result)
    return plan, result, reports


def assert_closed(url):
    address = urlsplit(url)
    connection = HTTPConnection(address.hostname, address.port, timeout=5)
    try:
        connection.request("GET", "/v1/health")
    except ConnectionRefusedError:
        return
    finally:
        connection.close()
    raise RuntimeError("The dashboard was still accepting requests during standalone replay")


def browser_and_replay(store, result, output):
    catalog = Catalog(store)
    ids = {row["test"].split("/")[-1]: row["id"] for row in result["attempts"]}
    mismatch_id = ids["numerical-mismatch"]
    mismatch_spec, mismatch = catalog.replay.bundle(mismatch_id, catalog.portable[mismatch_id])
    require(set(mismatch_spec["phases"]) == set(native_dsl.PHASES), "the numerical case lost a replay phase")
    require(any(tree["id"] == "dependencies" and tree["read_only"] for tree in mismatch_spec["trees"]),
            "the comparison oracle is writable in replay")
    with service(store) as url:
        opened = read_json(url, f"/v1/attempts/{mismatch_id}")
        require(opened["raw_tag"] == "DiffPgmOut" and opened["target"] == "linux/amd64",
                "the native numerical mismatch is absent from the dashboard API")
        browser = [os.environ.get("CTI_NODE", "node"), str(HERE / "browser.cjs"), url,
                   result["run_id"], mismatch_id, str(output)]
        check = subprocess.run(browser, cwd=ROOT, capture_output=True, timeout=90)
        (output / "browser.log").write_bytes(check.stdout + check.stderr)
        require(check.returncode == 0, f"Native DSL dashboard check failed. See {output / 'browser.log'}")
    assert_closed(url)
    numeric = output / "numerical-replay.zip"
    require(numeric.read_bytes() == mismatch, "dashboard replay download differs from the captured bundle")
    frozen = store.records()
    restored = store.export(output / "restored")
    restored.recover()
    require(restored.records() == frozen, "the exported native store changed the original attempts")
    replay_catalog = Catalog(restored)
    require(replay_catalog.replay.bundle(mismatch_id, replay_catalog.portable[mismatch_id])[1] == mismatch,
            "rehydrated numerical bundle differs from the acknowledged capture")
    (output / "original-inputs.tar").rename(output / "relocated-inputs.tar")
    store.root.rename(output / "retained-original-store")
    registry = output / "portable-sessions"

    ready = json.loads(invoke(registry, "open", "--bundle", numeric, "--no-attach", "--json"))
    require(ready["readiness"]["replay_ready"], "the sealed DSL capture is not replayable")
    session = ready["session_id"]
    try:
        for name in native_dsl.PHASES:
            invoke(registry, "phase", session, name, expect=1 if name == "compare" else 0)
        repeated = json.loads(invoke(registry, "exec", session, "--", "cat", "comparisons.json"))
        require([item["status"] for item in repeated] == ["FAIL"], "the relocated numerical comparison changed")
        invoke(registry, "exec", session, "--", "touch", native_dsl.DEPENDENCIES + "/negative/mutation", expect=1)
    finally:
        invoke(registry, "remove", session)
    original = Store(output / "retained-original-store")
    require(original.records() == frozen and restored.records() == frozen, "replay modified retained history")
    return {"dashboard_shut_down": True, "dashboard_screenshot": "dashboard-numerical.png",
            "numerical_attempt": mismatch_id, "numerical_verdict": "DiffPgmOut",
            "numerical_replay_phases": list(mismatch_spec["phases"]),
            "numerical_bundle_sha256": sha256(mismatch), "store_restored_exactly": True, "browser_argv": browser}


def reject_unavailable(store, packet, plan):
    entries = archive_entries(packet)
    manifest = json.loads(entries["dsl.json"].data)
    case = next(case for case in manifest["cases"] if case["target"] == "cuda/sm_90")
    case["phases"].insert(-1, phase("run", [["python3", "-B", "verify.py", "selected.cu"]]))
    entries["dsl.json"] = Entry(0o644, canonical(manifest))
    before = store.records()
    try:
        resolve_plan(store, pack(entries), plan["image_id"])
    except ResolutionError as exc:
        require(exc.code == "remote_dsl_target", str(exc))
    else:
        raise RuntimeError("A CUDA job was accepted by the local CPU executor")
    try:
        resolve_plan(store, packet, "sha256:" + "0" * 64)
    except WorkerError as exc:
        require(exc.code == "image_unavailable", str(exc))
    else:
        raise RuntimeError("A missing DSL runtime was accepted")
    require(store.records() == before, "An unavailable execution path committed a plan")
    return ["remote_dsl_target", "image_unavailable"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--gemm-source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep acceptance output outside the checkout")
    output.mkdir(mode=0o700)
    before = inventory()
    store = Store.create(output / "state")
    import_phase0(store)
    packet, historical_sha = fixtures(args.gemm_source)
    plan, result, reports = smoke_cases(store, packet, args.image, output)
    controls = reject_unavailable(store, packet, plan)
    replay = browser_and_replay(store, result, output)
    require(before == inventory(), "The native DSL cases leaked Docker resources")
    write(output / "receipt.json", {"schema": "opencti.phase4-acceptance/v1", "plan": plan["id"], "image": args.image,
                                    "checked_at": datetime.now(timezone.utc).isoformat(), "native": result,
                                    "comparisons": reports, "historical_input_sha256": historical_sha,
                                    "inputs_sha256": plan["inputs_sha256"], "replay": replay,
                                    "unavailable_controls": controls, "docker_inventory_restored": True})
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
