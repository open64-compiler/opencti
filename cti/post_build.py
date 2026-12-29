"""Run a fixed Open64 suite after a successful build and publish its comparison."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from .backends.docker import PLATFORM as IMAGE_PLATFORM
from .catalog import identity
from .ingest import BINARY_LIMIT, Batch, ROOT
from .native_catalog import prepare, resolve_plan
from .native_harness import execute as execute_native
from .config import DEFAULT_PORT
from .snapshots import Entry, pack
from .store import Store, atomic_write, canonical, sha256
from .worker_inputs import DEFAULT_OPTIONS, collect_artifacts
from tools.cti_reservation.slurm import state_code

H20_UNIT = "CUDA/h20"
H20_SRC = Path(H20_UNIT) / "Src"
GEMM = H20_UNIT + "/gemm"
SOFTMAX = H20_UNIT + "/softmax_strict"
H20_TESTS = {GEMM, SOFTMAX}
GEMM_SOURCE = H20_SRC / "selected.cu"
SOFTMAX_SOURCE = H20_SRC / "tests/softmax_strict/selected.cu"
GEMM_RECIPE = "compile_gemm_openpy_docker.sh"
GEMM_HOST_INPUTS = (GEMM_RECIPE, "pilot_gemm.py", "gemm-openpy")
SOFTMAX_RECIPE = "compile_softmax_openpy_docker.sh"
SOFTMAX_HOST_INPUTS = (SOFTMAX_RECIPE, "pilot_softmax.py")
DEFAULT_CAMPAIGN = "Open64 revisions"
SOURCE_GEMM_CAMPAIGN = "Open64 GEMM source-to-H20"


def file_hash(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def fixed_tests(list_path):
    tests = [line.strip() for line in list_path.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if not tests or len(set(tests)) != len(tests):
        raise ValueError("the fixed test list must contain unique case paths")
    for test in tests:
        if (not re.fullmatch(r"[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+){2,}", test)
                or any(part in (".", "..") for part in test.split("/"))
                or (test not in H20_TESTS and not test.startswith("Regression/"))):
            raise ValueError(f"unsupported test path: {test}")
    return tests


def inputs(args, tests, work):
    """Snapshot suite content and exclude the candidate kernel from the reference identity."""
    groups = work / "groups"
    compile_gemm = GEMM in tests and args.gemm_kernel is None
    has_h20 = not H20_TESTS.isdisjoint(tests)
    discard = shutil.ignore_patterns(".DS_Store", ".git", "compare.results", ".h20-build")

    def ignore(directory, names):
        ignored = set(discard(directory, names))
        if has_h20 and Path(directory) == args.groups:
            ignored.add("artifacts")
        if GEMM in tests and Path(directory) == args.groups / H20_SRC:
            ignored.add(GEMM_SOURCE.name)
            if not compile_gemm:
                ignored.update(GEMM_HOST_INPUTS)
        if SOFTMAX in tests and Path(directory) == args.groups / SOFTMAX_SOURCE.parent:
            ignored.add(SOFTMAX_SOURCE.name)
        return ignored

    shutil.copytree(args.groups, groups, symlinks=True, ignore=ignore)
    paths = {}
    for path in sorted(groups.rglob("*")):
        relative = path.relative_to(groups)
        original = args.groups / relative
        if original == args.tests or original == args.options:
            continue
        if path.is_symlink():
            if groups not in path.resolve().parents:
                raise ValueError(f"test input link leaves the fixed suite: {relative}")
            paths[relative.as_posix()] = ["link", str(path.readlink())]
        elif path.is_file():
            paths[relative.as_posix()] = [path.stat().st_mode & 0o111, file_hash(path)]
    options = DEFAULT_OPTIONS.encode() + (b"\n" + args.options.read_bytes() if args.options else b"")
    (work / "run.opt").write_bytes(options)
    suite = {"tests": tests, "files": paths, "options": sha256(options)}
    if compile_gemm:
        suite["gemm_pipeline"] = "openpy"
    if SOFTMAX in tests:
        suite["softmax_strict_pipeline"] = "openpy"
    signature = sha256(canonical(suite))
    kernel = None
    if GEMM in tests:
        source = groups / GEMM_SOURCE
        if not (source.parent / "tests/gemm/case.mk").is_file():
            raise ValueError("GEMM is missing from CUDA/h20")
        if not compile_gemm:
            if not args.gemm_kernel.is_file() or not args.gemm_kernel.stat().st_size:
                raise ValueError("GEMM needs a nonempty CUDA file")
            shutil.copyfile(args.gemm_kernel, source)
            kernel = file_hash(source)
    if SOFTMAX in tests and not (groups / SOFTMAX_SOURCE.parent / "case.mk").is_file():
        raise ValueError("strict softmax is missing from CUDA/h20")
    return groups, signature, kernel


def mount(source, target, readonly=False):
    if any(char in str(source) for char in (",", "\n", "\r")):
        raise ValueError(f"unsupported Docker bind path: {source}")
    return ["--mount", f"type=bind,src={source},dst={target}" + (",readonly" if readonly else "")]


def docker_worker(args):
    result = subprocess.check_output(["docker", "image", "inspect", args.image], timeout=30)
    image = json.loads(result)[0]
    if image["Os"] + "/" + image["Architecture"] != IMAGE_PLATFORM:
        raise ValueError("select a local linux/amd64 worker image")
    command = ["docker", "run", "--rm", "--pull=never", "--platform", IMAGE_PLATFORM,
               "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    return command, image["Id"]


def compiler_prefix_identity(prefix):
    if prefix is None:
        return None
    if not prefix.is_dir():
        raise ValueError(f"Open64 install directory does not exist: {prefix}")
    files = {}
    for path in sorted(prefix.rglob("*")):
        relative = path.relative_to(prefix).as_posix()
        if path.is_symlink():
            files[relative] = ["link", str(path.readlink())]
        elif path.is_file():
            files[relative] = [path.stat().st_mode & 0o111, file_hash(path)]
    return sha256(canonical(files))


def softmax_inputs(groups, execution):
    """Give the softmax generator its original local unit layout."""
    source = groups / H20_SRC
    unit = execution / "softmax-inputs"
    local = unit / "Src"
    local.mkdir(parents=True)
    shutil.copy2(source.parent / "tmconfig", unit)
    for name in ("Makefile.CTI", "run-cti-test.sh", "run_h20_softmax.sh"):
        shutil.copy2(source / name, local)
    case = SOFTMAX_SOURCE.parent.relative_to(H20_SRC)
    shutil.copytree(source / case, local / case, symlinks=True)
    return local


def h20_host_compile(groups, execution, output, signature, timeout, test):
    """Run the laptop recipe once and preserve its exact CUDA bytes for H20 retry."""
    if test == GEMM:
        name, source, recipe, host_inputs = "gemm", GEMM_SOURCE, GEMM_RECIPE, GEMM_HOST_INPUTS
        generated = Path("selected/selected.cu")
        local_inputs = execution / "gemm-inputs"
        local_inputs.mkdir()
    else:
        name, source, recipe, host_inputs = "softmax", SOFTMAX_SOURCE, SOFTMAX_RECIPE, SOFTMAX_HOST_INPUTS
        generated = Path("strict_softmax.cu")
        local_inputs = softmax_inputs(groups, execution)

    for filename in host_inputs:
        path = groups / H20_SRC / filename
        if path.is_symlink() or not path.exists():
            raise ValueError(f"missing regular laptop compilation input: {path}")
        shutil.move(path, local_inputs / filename)

    saved = output / f"{name}-host.json"
    if saved.is_file():
        receipt = json.loads(saved.read_bytes())
        compiled = (output / receipt["compile_dir"]).resolve()
        if receipt["suite"] != signature or output.resolve() not in compiled.parents:
            raise ValueError("saved laptop compilation belongs to a different suite")
        produced = compiled / generated
        if file_hash(produced) != receipt["cuda_sha256"]:
            raise ValueError("saved laptop CUDA digest does not match the H20 handoff")
        log_path = compiled.parent / "laptop-compile.log"
    else:
        if (output / "h20-inputs.json").exists():
            raise ValueError("saved H20 inputs require the retained laptop compilation")
        stage = execution / f"{name}-compiler"
        stage.mkdir()
        log_path = stage / "laptop-compile.log"
        with log_path.open("wb") as stream:
            result = subprocess.run(
                ["/bin/bash", str(local_inputs / recipe)], cwd=local_inputs,
                env={**os.environ, f"OPEN64_{name.upper()}_OUTPUT_ROOT": str(stage)}, stdout=stream,
                stderr=subprocess.STDOUT, timeout=timeout,
            )
        outputs = sorted(stage.glob(f"{name}.*"))
        if len(outputs) != 1 or not (outputs[0] / generated.parent / "openpy.log").is_file():
            raise ValueError(f"laptop OpenPy did not start; inspect {log_path}")
        compiled, = outputs
        produced = compiled / generated
        if result.returncode == 0 and (not produced.is_file() or not produced.stat().st_size
                                       or not (produced.parent / "whirl2c.log").is_file()):
            raise ValueError(f"laptop compiler did not retain the CUDA output and emission log; inspect {log_path}")
        receipt = {"suite": signature, "compile_dir": str(compiled.relative_to(output)),
                   "cuda_sha256": file_hash(produced) if result.returncode == 0 else None}
        if receipt["cuda_sha256"]:
            atomic_write(saved, canonical(receipt))

    artifact_names = {recipe: recipe, f"pilot_{name}.py": f"pilot_{name}.py"}
    if test == GEMM:
        artifact_names.update({"profile.json": "gemm-openpy/profile.json", "model.json": "gemm-openpy/model.json"})
    artifacts = collect_artifacts(local_inputs, artifact_names)
    artifacts.update(collect_artifacts(produced.parent, {
        filename: filename for filename in ("openpy.log", "whirl2c.log", produced.name)
    }))
    artifacts.update(collect_artifacts(log_path.parent, {log_path.name: log_path.name}))
    if receipt["cuda_sha256"]:
        shutil.copyfile(produced, groups / source)
    return receipt["cuda_sha256"], artifacts, log_path.read_bytes()


def h20_case_groups(groups, execution, case):
    """Stage only the requested H20 case and the shared runtime wrapper."""
    source = groups / H20_SRC
    destination = execution / ("h20-" + case)

    def ignore(directory, names):
        path = Path(directory)
        if path == source:
            excluded = {*GEMM_HOST_INPUTS, *SOFTMAX_HOST_INPUTS, "softmax-openpy"}
            if case != "gemm":
                excluded.update(("gemm_driver.cu", "selected.cu"))
            return excluded.intersection(names)
        if path == source / "tests":
            return set(names) - {case}
        return ()

    shutil.copytree(groups / H20_UNIT, destination / H20_UNIT, ignore=ignore, symlinks=True)
    return destination


def native_cpu_packet(groups, unit, options):
    entries = {"run.opt": Entry(0o644, options)}
    parts = unit.split("/")
    configs = [Path("tmconfig"), *(Path(*parts[:i]) / "tmconfig" for i in range(1, len(parts) + 1))]
    paths = [groups / name for name in configs]
    paths.extend((groups / unit).rglob("*"))
    for path in sorted(set(paths)):
        if not path.is_file():
            continue
        if groups.resolve() not in path.resolve().parents:
            raise ValueError(f"CPU test input leaves the snapshot: {path.relative_to(groups)}")
        entries["groups/" + path.relative_to(groups).as_posix()] = Entry(path.stat().st_mode & 0o777, path.read_bytes())
    return pack(entries)


def cpu_results(args, tests, groups, output):
    """Run the same immutable selections using the Python-only native harness."""
    units = {}
    for test in tests:
        unit, filename = test.rsplit("/", 1)
        source = groups / unit / "Src"
        if not source.is_dir() or filename not in {path.name for path in source.iterdir()}:
            raise ValueError(f"cannot find the exact test {test}")
        units.setdefault(unit, []).append(filename)
    command, image = docker_worker(args)
    prefix = compiler_prefix_identity(args.compiler_prefix)
    worker = {"image": image, "prefix_sha256": prefix}
    if prefix:
        image = prefix_image(args, image, prefix, output)
        worker["execution_image"] = image
    probe = ("/opt/open64/bin/opencc --version 2>&1 && sha256sum /opt/open64/bin/opencc")
    facts = subprocess.check_output(command + ["--entrypoint", "/bin/bash", image, "-ec", probe],
                                    text=True, timeout=60)
    version, driver = facts.strip().rsplit("\n", 1)
    if "open64" not in version.lower():
        raise ValueError("the selected worker must run Open64")
    worker.update(version=version, driver_sha256=driver.split()[0], harness="native")
    state = Store.create(output / "cpu-state")
    options = (groups.parent / "run.opt").read_bytes()
    results, logs = {}, []
    for number, (unit, filenames) in enumerate(units.items(), 1):
        packet = native_cpu_packet(groups, unit, options)
        overrides = [f"SELECTIONS={unit}", "TESTS=" + " ".join(filenames), "SKIP_SELECTIONS=",
                     "CC=/opt/open64/bin/opencc", "CXX=/opt/open64/bin/openCC",
                     "FC=/opt/open64/bin/openf90"]
        plan = resolve_plan(state, packet, image, late=overrides, native_only=True)
        expected = {unit + "/" + name for name in filenames}
        if {test["id"] for test in plan["tests"]} != expected:
            raise ValueError(f"{unit}: native discovery did not resolve all requested test identities")
        key = f"cpu-{number}"
        prepare(state, plan["id"], key)
        result = execute_native(state, key)
        if result["state"] != "completed" or result["totals"] is None:
            raise ValueError(f"{unit}: native results are incomplete. See {state.root}")
        logs.append(canonical(result))
        manifests = {identity("attempt", item["key"]): item["data"] for item in state.records()
                     if item["kind"] == "manifest" and item["key"][1] == key}
        for attempt in result["attempts"]:
            files = {file["path"]: state.read_object(file["sha256"]) for file in manifests[attempt["id"]]["entries"]
                     if file["sha256"]}
            results[attempt["test"]] = (attempt["tag"], files)
    return results, logs, worker


def prefix_image(args, base, digest, output):
    """Bake a supplied compiler into an immutable image for execution and replay."""
    context = output / "compiler-context"
    context.mkdir()
    shutil.copytree(args.compiler_prefix, context / "open64", symlinks=True)
    if compiler_prefix_identity(context / "open64") != digest:
        raise ValueError("the compiler install changed during snapshotting")
    base_tag = "opencti-post-build-base:" + base.removeprefix("sha256:")
    tag = "opencti-post-build-prefix:" + sha256(canonical([base, digest]))
    (context / "Dockerfile").write_text(
        f"FROM {base_tag}\nRUN rm -rf /opt/open64\nCOPY open64 /opt/open64\n"
    )
    subprocess.run(["docker", "image", "tag", base, base_tag], check=True, timeout=30)
    subprocess.run(["docker", "build", "--network", "none", "--pull=false", "--platform", IMAGE_PLATFORM,
                    "--tag", tag, str(context)], stdout=sys.stderr, check=True, timeout=args.timeout)
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", tag],
                                    text=True, timeout=30).strip()
    shutil.rmtree(context)
    return image


def h20_result(args, groups, output, case="gemm"):
    """Use the deployed H20 reservation runner and require a collected terminal verdict."""
    target = output / "h20"
    log_path = output / "h20-runner.log"
    tag_prefix = "Gemm" if case == "gemm" else "Softmax"
    saved = list(target.glob("*/request.json"))
    if len(saved) > 1:
        raise ValueError(f"multiple saved H20 requests in {target}")
    if saved:
        request = json.loads(saved[0].read_text())
        if request["profile"] != args.h20_profile:
            raise ValueError("resume the existing H20 reservation using its original profile")
        mode = ["--resume", str(saved[0].parent)]
    else:
        mode = ["--groups", str(groups), "--unit", H20_UNIT, "--case", case,
                "--profile", args.h20_profile, "--node", args.h20_node, "--staging", args.h20_staging,
                "--nvcc", args.h20_nvcc, "--results", str(target)]
    with log_path.open("wb") as stream:
        result = subprocess.run(
            [sys.executable, str(ROOT / "validation/h20-pilot/run-gemm.py"), "--host", args.h20_host, *mode],
            stdout=stream, stderr=subprocess.STDOUT, timeout=max(args.timeout, 1200),
        )
    reservations = list(target.glob("*/reservation.json"))
    if len(reservations) != 1 or result.returncode not in (0, 1):
        raise ValueError(f"H20 did not return a completed comparison; inspect {log_path}")
    path = reservations[0]
    terminal = json.loads(path.read_text())
    artifacts = collect_artifacts(path.parent, {
        name: name for name in ("reservation.json", "stdout.log", "stderr.log", "compare.results")
    })
    slurm = terminal.get("slurm") or {}
    completed = terminal["state"] == "completed" and slurm.get("exit_code") == 0
    if ("stdout.log" not in artifacts or "stderr.log" not in artifacts or terminal["allocation"] != "released"):
        raise ValueError(f"H20 did not collect {case} logs after release; inspect {log_path}")
    if result.returncode == 0 and completed and artifacts.get("compare.results") == b"":
        return "SuccessExec", artifacts, log_path.read_bytes()
    if (result.returncode == 1 and terminal["state"] == "failed"
            and state_code(slurm.get("state")) == "FAILED" and slurm.get("exit_code")
            and f"[{case}] BUILD".encode() in artifacts["stdout.log"]):
        tag = tag_prefix + ("Failed" if f"[{case}] RUN".encode() in artifacts["stdout.log"] else "BuildFailed")
        return tag, artifacts, log_path.read_bytes()
    raise ValueError(f"H20 {case} outcome is unavailable ({terminal['state']}); inspect {log_path}")


@contextmanager
def state_transaction(root, create):
    """Serialize campaign commands without holding the store writer lock during a build."""
    root.parent.mkdir(parents=True, exist_ok=True)
    with (root.parent / f".{root.name}.open64-post-build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield Store.create(root) if create and not root.exists() else Store(root)


def classify(reference, current):
    categories = {}
    for test, tag in current.items():
        passed = tag == "SuccessExec"
        before = reference.get(test) if reference is not None else None
        if before is None:
            category = "passed" if passed else "failed"
        elif passed:
            category = "passed" if before == "SuccessExec" else "fixed"
        elif before == "SuccessExec":
            category = "new"
        else:
            category = "unchanged" if before == tag else "changed_failure"
        categories[test] = category
    return categories


def campaign_records(store, campaign):
    runs, approval = {}, None
    for row in store.records():
        if row["kind"] == "run" and row["key"][0] == campaign:
            runs[row["key"][1]] = row["data"]
        elif row["kind"] == "annotation" and row["key"] == [campaign]:
            approval = row
    return runs, approval


def result_code(report):
    if report["status"] == "approved_reference":
        return 0
    if report["reference"] is None:
        return 2
    return int(bool(report["new_regressions"] or report["changed_failures"]))


def run(args, store, campaign, tests, started):
    runs, approval = campaign_records(store, campaign)
    root = store.root.parent / "regression-runs"
    root.mkdir(exist_ok=True, mode=0o700)
    output = root / (sha256(canonical([store.root.name, campaign]))[:12] + "-" + args.revision)
    output.mkdir(exist_ok=True, mode=0o700)
    print(f"OpenCTI run files: {output}", file=sys.stderr, flush=True)
    execution = Path(tempfile.mkdtemp(dir=output, prefix="attempt-"))
    groups, signature, kernel = inputs(args, tests, execution)
    compile_gemm = GEMM in tests and args.gemm_kernel is None
    cpu = [test for test in tests if test not in H20_TESTS]
    reference = runs[approval["data"]["revision"]] if approval else None
    if reference and reference["suite_sha256"] != signature:
        raise ValueError("fixed tests, options or test inputs changed; use a new campaign for this suite")
    prior = runs.get(args.revision)
    if prior is not None:
        # A retry of a published revision returns its original, immutable comparison.
        if (prior["suite_sha256"] != signature
                or (not compile_gemm and prior["kernel_sha256"] != kernel)):
            raise ValueError("this revision already has different inputs in this campaign")
        if cpu:
            worker = prior["report"]["worker"]
            if (worker["image"] != docker_worker(args)[1]
                    or worker.get("prefix_sha256") != compiler_prefix_identity(args.compiler_prefix)):
                raise ValueError("this revision already has results for a different compiler or worker")
        shutil.rmtree(execution)
        report = prior["report"]
        if report["reference"] is None and approval and approval["data"]["revision"] == args.revision:
            return {**report, "status": "approved_reference"}
        return report

    results, logs, worker = {}, [], {}
    if cpu:
        results, logs, worker = cpu_results(args, cpu, groups, execution)
    phases, h20_kernels = {}, {}
    for test in tests:
        if test not in H20_TESTS:
            continue
        case = test.rsplit("/", 1)[1]
        is_gemm = test == GEMM
        case_output = output if is_gemm else output / case
        case_output.mkdir(exist_ok=True, mode=0o700)
        case_execution = execution if is_gemm else case_output / execution.name
        case_execution.mkdir(exist_ok=True, mode=0o700)
        case_kernel = kernel if is_gemm else None
        case_phases = phases[test] = []
        artifacts = {}
        if compile_gemm or not is_gemm:
            case_kernel, artifacts, log = h20_host_compile(
                groups, case_execution, case_output, signature, args.timeout, test,
            )
            logs.append(log)
            recipe = GEMM_RECIPE if is_gemm else SOFTMAX_RECIPE
            case_phases.append(("Laptop OpenPy and CUDA emission", recipe, "passed" if case_kernel else "failed"))
        h20_kernels[test] = case_kernel
        if case_kernel:
            request_key = {
                "suite": signature, "kernel": case_kernel, "host": args.h20_host, "profile": args.h20_profile,
                "node": args.h20_node, "staging": args.h20_staging, "nvcc": args.h20_nvcc,
            }
            metadata = case_output / "h20-inputs.json"
            if metadata.exists():
                if json.loads(metadata.read_text()) != request_key:
                    raise ValueError("this revision has a saved H20 attempt with different inputs or routing")
            else:
                atomic_write(metadata, canonical(request_key))
            selected = h20_case_groups(groups, execution, case) if SOFTMAX in tests else groups
            tag, remote_artifacts, log = h20_result(args, selected, case_output, case)
            artifacts.update(remote_artifacts)
            logs.append(log)
        else:
            tag = "GemmHostCompileFailed" if is_gemm else "SoftmaxHostCompileFailed"
        case_phases.extend([
            ("H20 nvcc compile and link", None,
             "not_run" if not case_kernel else "failed" if tag.endswith("BuildFailed") else "passed"),
            ("H20 run and verify", None,
             "passed" if tag == "SuccessExec" else "failed" if tag in ("GemmFailed", "SoftmaxFailed") else "not_run"),
        ])
        results[test] = (tag, artifacts)
    kernel = h20_kernels.get(GEMM)
    tags = {test: results[test][0] for test in tests}
    categories = classify(reference["result_tags"] if reference else None, tags)
    passed = sum(tag == "SuccessExec" for tag in tags.values())
    totals = [len(tests), passed, len(tests) - passed]
    report = {
        "status": "compared" if reference else "awaiting_baseline",
        "revision": args.revision, "total": totals[0], "passed": totals[1], "failed": totals[2],
        "reference": ({"revision": approval["data"]["revision"], "passed": reference["totals"][1],
                       "failed": reference["totals"][2]} if reference else None),
        "new_regressions": [test for test in tests if categories[test] == "new"],
        "changed_failures": [test for test in tests if categories[test] == "changed_failure"],
        "fixed": [test for test in tests if categories[test] == "fixed"],
        "worker": worker, "run_files": str(output), "gemm_kernel_sha256": kernel,
    }
    if GEMM in tests:
        report["gemm_pipeline"] = "openpy" if compile_gemm else "staged_cuda"
    if SOFTMAX in tests:
        report["h20_kernel_sha256"] = h20_kernels
    batch = Batch()
    batch.add("campaign", [campaign], {"label": args.campaign, "group": "open64-revisions"})
    run_key = [campaign, args.revision]
    log_digest = batch.data(b"\n".join(logs)[:BINARY_LIMIT])
    options = {"compiler platform": IMAGE_PLATFORM}
    if GEMM in tests:
        options["GEMM"] = "Laptop OpenPy to H20" if compile_gemm else "Staged CUDA on H20"
    if SOFTMAX in tests:
        options["Strict softmax"] = "Laptop OpenPy to H20"
    batch.add("run", run_key, {
        "label": args.revision, "state": "completed", "order": len(runs) + 1, "totals": totals,
        "started_at": started, "log_digest": log_digest, "compiler": worker.get("version", "Open64"),
        "options": options, "suite_sha256": signature, "kernel_sha256": kernel,
        "result_tags": tags, "regression": {"reference": report["reference"], **{
            key: len(report[key]) for key in ("new_regressions", "changed_failures", "fixed")}},
        "report": report,
    }, [log_digest])
    native_state = Store(execution / "cpu-state") if (execution / "cpu-state" / "head.json").is_file() else None
    native_records = native_state.records() if native_state else ()
    native_attempts = {item["key"][2]: item for item in native_records
                       if item["kind"] == "attempt" and "native_result" in item["data"]}
    native_records = {(item["kind"], tuple(item["key"])): item for item in native_records}
    for test, (tag, files) in results.items():
        batch.add("test", [campaign, test], {"label": test})
        key = run_key + [test, "original"]
        attempt = {"label": test, "status": "passed" if tag == "SuccessExec" else "failed",
                   "category": categories[test], "raw_tag": tag, "preservation": "inspection_only"}
        if test in native_attempts:
            original = native_attempts[test]
            original_key = tuple(original["key"])
            data = original["data"]
            for field in ("native_replay", "native_baseline_id", "expected_rejection"):
                if field in data:
                    attempt[field] = data[field]
        batch.add("attempt", key, attempt)
        if test in native_attempts:
            for index, info in enumerate(data["native_result"]["phases"], 1):
                phase = info["phase"]
                facts = native_records["phase", (*original_key, phase)]["data"]
                batch.add("phase", [*key, phase], facts)
                batch.add("event", [*key, f"phase.{phase}"], {"sequence": index, **info})
            if "native_replay" in data:
                retain_cpu_replay(batch, native_state, native_records, original_key, key, data)
        for order, (phase, recipe, outcome) in enumerate(reversed(phases.get(test, ())), 1):
            batch.add("phase", key + [phase], {"phase": phase, "recipe": recipe, "outcome": outcome, "order": order})
        batch.artifact(key, files)
        if test in native_attempts and "native_replay" in data:
            batch.add("collection", key, {"state": "acknowledged", "manifest_version": 1})
    store.commit("open64-regression:" + campaign + ":" + args.revision, batch.records, batch.objects)
    return report


def retain_cpu_replay(batch, state, records, original, key, data):
    original_pin = ("native-retention:" + identity("attempt", list(original)),)
    pin = records["pin", original_pin]["data"]
    roles = {name: batch.data(state.read_object(digest)) for name, digest in pin["roles"].items()}
    batch.add("pin", ["native-retention:" + identity("attempt", key)], {**pin, "roles": roles}, roles.values())
    if "native_baseline_id" in data:
        baseline_id = data["native_baseline_id"]
        baseline = records["baseline", (baseline_id,)]["data"]
        if not any(item["kind"] == "baseline" and item["key"] == [baseline_id] for item in batch.records):
            batch.add("baseline", [baseline_id], baseline, [baseline["sha256"]])


def approve(args, store, campaign):
    runs, previous = campaign_records(store, campaign)
    if args.revision not in runs:
        raise ValueError("record a completed run of this suite before approving it")
    if not previous or previous["data"]["revision"] != args.revision:
        batch = Batch()
        version = previous["version"] + 1 if previous else 1
        batch.add("annotation", [campaign], {"revision": args.revision})
        batch.records[0]["version"] = version
        store.commit(f"open64-approval:{campaign}:{version}", batch.records)
    return {"status": "approved", "revision": args.revision, "totals": runs[args.revision]["totals"]}


def kernel_stamp(path):
    if path and path.is_file():
        info = path.stat()
        return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True, help="private Phase 1 results store")
    parser.add_argument("--campaign", help="results campaign; source-mode GEMM defaults to Open64 GEMM source-to-H20")
    commands = parser.add_subparsers(dest="action", required=True)
    execute = commands.add_parser("run", help="run after a successful build")
    approval = commands.add_parser("approve", help="approve a recorded reference for subsequent builds")
    for command in (execute, approval):
        command.add_argument("--revision", required=True, help="full compiler Git object ID")
    execute.add_argument("--groups", type=Path, required=True, help="CTI_GROUPS root")
    execute.add_argument("--tests", type=Path, required=True, help="fixed list of exact case paths")
    execute.add_argument("--options", type=Path, help="literal OpenCTI .opt overrides")
    execute.add_argument("--image", help="local linux/amd64 image with Open64 and native worker tools")
    execute.add_argument("--compiler-prefix", type=Path, help="optional Open64 install to snapshot into the worker image")
    execute.add_argument("--gemm-kernel", type=Path, help="opt in to testing a pre-generated CUDA file on H20")
    execute.add_argument("--h20-host")
    execute.add_argument("--h20-node")
    execute.add_argument("--h20-staging")
    execute.add_argument("--h20-profile", default="h20-pilot")
    execute.add_argument("--h20-nvcc", default="/usr/local/cuda/bin/nvcc")
    execute.add_argument("--timeout", type=int, default=1800, help="timeout in seconds per laptop compilation or CPU unit")
    execute.add_argument("--dashboard-port", type=int, default=DEFAULT_PORT,
                         help="loopback port of the dashboard serving this results store")
    execute.add_argument("--build", nargs=argparse.REMAINDER, help="optional build command; place last")
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", args.revision):
            raise ValueError("supply the full lowercase compiler Git object ID")
        state = args.state_dir.expanduser().resolve()
        if state == ROOT or ROOT in state.parents:
            raise ValueError("store state must be outside the checkout")
        if args.action == "run":
            if not 1 <= args.dashboard_port <= 65535:
                raise ValueError("supply a dashboard port from 1 to 65535")
            for name in ("groups", "tests", "options", "gemm_kernel", "compiler_prefix"):
                path = getattr(args, name)
                if path is not None:
                    setattr(args, name, path.expanduser().resolve())
            tests = fixed_tests(args.tests)
            if (args.groups in (state, state.parent) or args.groups in state.parent.parents
                    or state in args.groups.parents):
                raise ValueError("keep run state outside CTI_GROUPS")
            if any(test not in H20_TESTS for test in tests) and not args.image:
                raise ValueError("CPU regression tests need a configured --image")
            if not H20_TESTS.isdisjoint(tests) and not all((args.h20_host, args.h20_node, args.h20_staging)):
                raise ValueError("H20 cases need the configured host, node and staging root")
            if H20_TESTS.issubset(tests) and args.gemm_kernel is None:
                build_dir = os.environ.get("OPEN64_LINUX_BUILD_DIR")
                softmax_build = os.environ.get("OPEN64_SOFTMAX_LINUX_BUILD_DIR") or build_dir
                if not build_dir or Path(build_dir).resolve() != Path(softmax_build).resolve():
                    raise ValueError("set OPEN64_LINUX_BUILD_DIR to one Linux build for both H20 cases")
            if args.timeout <= 0 or args.build == []:
                raise ValueError("supply a positive timeout and a command after --build")
            if args.campaign is None and SOFTMAX not in tests and GEMM in tests and args.gemm_kernel is None:
                args.campaign = SOURCE_GEMM_CAMPAIGN
        if args.campaign is None:
            args.campaign = DEFAULT_CAMPAIGN
        if not args.campaign.strip() or len(args.campaign) > 100:
            raise ValueError("supply a campaign label of 1–100 characters")
        campaign = "open64-revisions:" + args.campaign
        with state_transaction(state, create=args.action == "run") as store:
            if args.action == "run":
                if args.build:
                    before = kernel_stamp(args.gemm_kernel)
                    built = subprocess.run(args.build)
                    if built.returncode:
                        return built.returncode if built.returncode > 0 else 128 - built.returncode
                    if GEMM in tests and args.gemm_kernel and before == kernel_stamp(args.gemm_kernel):
                        raise ValueError("the successful build did not produce a new GEMM kernel artifact")
                report = run(args, store, campaign, tests, datetime.now(timezone.utc).isoformat())
            else:
                report = approve(args, store, campaign)
        if args.action == "run":
            identifier = identity("run", [campaign, report["revision"]])
            url = f"http://127.0.0.1:{args.dashboard_port}/?run={identifier}"
            report = {**report, "dashboard_url": url}
            print(f"View test results at {url}", file=sys.stderr)
        print(json.dumps(report, indent=2))
        return result_code(report) if args.action == "run" else 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"OpenCTI post-build: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
