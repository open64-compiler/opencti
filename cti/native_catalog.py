"""Resolve and retain native regression plans without launching tests."""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile
import uuid

from .adoption import capture_git_inputs, load_config as load_adoption_config
from .adapters import native_dsl, regression_suite
from .adapters.regression_catalog import CTI_HOME, GLOBAL, GROUPS, RegressionCatalog, ResolutionError, fail, opt_assignments, setting
from .adapters.native_recipe import build_recipe
from .adapters.native_regression import Options, helper
from .backends.docker import DockerWorker, WorkerError
from .catalog import identity
from .config import OPEN64_DSL, load_config
from .distribution import NATIVE_RELEASE
from .ingest import BINARY_LIMIT, Batch
from .records import SHA256, StoreError
from .registries import registry
from .snapshots import INPUT_ROOT, archive_entries, file_bytes, pack, read_regular
from .store import Store, canonical, sha256
from .worker_profiles import application_preflight, build_preflight, cross_build, load_profile, regression_preflight, resources, worker_for

PLAN = "opencti.native-regression-plan/v1"
LOCAL_PLAN = "opencti.native-local-plan/v1"
CAMPAIGN = "native-regression-plans"
RUN_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
NATIVE_OPTIONS = "native-open64-options-v1"
OPEN64_DEFAULTS = {
    "CTI_HOME": CTI_HOME, "CTI_GROUPS": GROUPS, "CTI_TARGET_OS": "Linux", "CTI_TARGET_ARCH": "x86_64",
    "CTI_COMPILE_HOST_OS": "Linux", "CTI_TARGET_COMPILER": "OPENCC",
    "PATH": "/opt/open64/bin:/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
    "EXT_TO_FE": "c:CC i:CC C:CXX cc:CXX cxx:CXX cpp:CXX f:FC f90:FC F:FC F90:FC i90:FC for:FC FOR:FC s:CC",
    "LANG_TYPE": "ALL", "TIME_LIMIT": "40", "CT_CHECK_EXIT": "true", "LINK_TESTS": "true", "RUN_TESTS": "true",
    "OUTPUT_COMPARE": "true", "RUN_TESTS_PAD_OUTPUT": "true", "OUTPUT_MASTER_SUFFIX": "out",
    "OUTPUT_COMPARE_SCRIPT": "outDiff.py", "CTI_OPT_SIGN": "-", "MASTER_FILE_PATH": "../Masters",
}
READER = Path(__file__).with_name("adapters") / "legacy_options.py"
READ_OPTIONS = f"""\
mkdir -p {INPUT_ROOT}
tar --no-same-owner -xf /cti-options/inputs.tar -C {INPUT_ROOT}
export CTI_HOME=/opt/cti LC_ALL=C
exec /usr/bin/python3 /cti-options/reader.py
"""
COLLECT_SCRIPTS = f"""\
mkdir -p {INPUT_ROOT}
tar --no-same-owner -xf /cti-options/inputs.tar -C {INPUT_ROOT}
exec /usr/bin/python3 - /cti-options/request.json <<'PY'
import hashlib, json, os, subprocess, sys
from pathlib import Path
request = json.loads(Path(sys.argv[1]).read_bytes())
source = Path(request['source'])
def snapshot():
    files = sorted(source.rglob('*'))
    if len(files) > 512:
        raise ValueError('catalogue side effects exceed the local limit')
    return {{str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in files if not path.is_symlink() and path.is_file()}}
before = snapshot()
with open('/tmp/collector.stdout','wb') as out, open('/tmp/collector.stderr','wb') as err:
    result = subprocess.run(request['argv'], stdout=out, stderr=err, cwd=source,
                             env={{**os.environ, **request['environment']}})
if Path('/tmp/collector.stdout').stat().st_size > 8192:
    raise ValueError('collector test list exceeds the local limit')
tests = Path('/tmp/collector.stdout').read_text().split()
print('OPENCTI_SCRIPT_CATALOG ' + json.dumps({{'tests': tests, 'code': result.returncode,
      'changed_private_inputs': before != snapshot()}}))
PY
"""


def read_stock_options(worker, packet, early, late, mode):
    """Evaluate stock configuration in a disposable local container with a read-only input mount."""
    owner = uuid.uuid4().hex
    with TemporaryDirectory(prefix="opencti-options-") as directory:
        root = Path(directory).resolve()
        (root / "inputs.tar").write_bytes(packet)
        (root / "reader.py").write_bytes(READER.read_bytes())
        (root / "request.json").write_bytes(canonical({"mode": mode, "global": sorted(GLOBAL),
                                                       "early": early, "late": late}))
        code, output, state = worker.run(owner, "options", ["/bin/bash", "-ec", READ_OPTIONS],
                                         [(root, "/cti-options", True)], timeout=15)
    marker = b"OPENCTI_CATALOG "
    rows = [line[len(marker):] for line in output.splitlines() if line.startswith(marker)]
    if code != 0 or state != "exited" or len(rows) != 1 or not output.endswith(b"\n"):
        if state == "timed_out":
            fail("stock_options_timeout", "The isolated stock option reader timed out")
        fail("stock_options_unavailable", "The isolated stock option reader could not return a complete response")
    try:
        result = json.loads(rows[0])
        if (set(result) != {"customizable", "layers", "catalog"} or not result["layers"]
                or any(not isinstance(name, str) for name in result["customizable"])):
            raise ValueError
        for origin, options in result["layers"]:
            if not isinstance(origin, str) or any(not isinstance(value, str) for value in options.values()):
                raise ValueError
    except (TypeError, ValueError, AttributeError) as exc:
        raise ResolutionError("stock_options_unavailable", "The stock option reader response is invalid") from exc
    return result


def stock_layers(result):
    effective = {}
    for origin, values in result["layers"]:
        effective = {key: effective[key] if key in effective and effective[key]["value"] == value
                     else {"value": value, "origin": origin} for key, value in values.items()}
    return effective


def collect_scripts(worker, packet, unit, options, *, native_only=False):
    opts = Options({"id": unit, "options": options})
    collector = opts.value("SCRIPT_TEST_COLLECTION_HOOK")
    if not collector:
        fail("collector_unavailable", f"{unit}: SCRIPT_TEST_COLLECTION_HOOK is missing")
    timeout = min(8, opts.timeout())
    source = f"{INPUT_ROOT}/groups/{unit}/Src"
    request = {"source": source, "environment": opts.environment(), "argv": [
        "/usr/bin/timeout", "--kill-after=1s", str(timeout), *helper(collector, unit, native_only=native_only), source,
    ]}
    with TemporaryDirectory(prefix="opencti-script-catalog-") as directory:
        root = Path(directory).resolve()
        (root / "inputs.tar").write_bytes(packet)
        (root / "request.json").write_bytes(canonical(request))
        code, raw, state = worker.run(uuid.uuid4().hex, "script-catalog", ["/bin/bash", "-ec", COLLECT_SCRIPTS],
                                      [(root, "/cti-options", True)], timeout=timeout + 6)
    marker = b"OPENCTI_SCRIPT_CATALOG "
    lines = [line[len(marker):] for line in raw.splitlines() if line.startswith(marker)]
    if state == "timed_out":
        fail("collector_timeout", f"{unit}: the collection hook exceeded its deadline")
    if code or state != "exited" or len(lines) != 1:
        fail("collector_failed", f"{unit}: the collection worker did not return a verified list")
    result = json.loads(lines[0])
    if result["code"] == 124:
        fail("collector_timeout", f"{unit}: the collection hook exceeded its deadline")
    if result["code"]:
        fail("collector_failed", f"{unit}: the collection hook exited {result['code']}")
    tests = result["tests"]
    if not isinstance(tests, list) or len(tests) > 256 or len(set(tests)) != len(tests):
        fail("invalid_collector_list", f"{unit}: duplicate or oversized test catalog")
    return {**result, "tests": sorted(tests), "hook": collector}


def discover_linux_scripts(entries, hook, unit, opts):
    """Run an explicitly reviewed collector under the submitter account."""
    if sys.platform != "linux" or os.geteuid() == 0 or any(e.link for e in entries.values()):
        fail("linux_collector", "Use a non-root Linux account and a packet without links")
    # Use the same Src layout and hook arguments as the worker. The hook is
    # trusted code. Limit output and time, and keep controller tokens out.
    with TemporaryDirectory(prefix="opencti-discovery-") as directory, TemporaryFile() as out:
        root = Path(directory).resolve()
        packet = root / "input"
        for name, entry in entries.items():
            path = packet / name
            if entry.data is None:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(entry.data)
                path.chmod(0o700 if entry.mode & 0o111 else 0o600)
        source = packet / "groups" / unit / "Src"
        command = packet / hook.removeprefix(INPUT_ROOT + "/")
        env = {k: v.replace(INPUT_ROOT, str(packet)) for k, v in opts.environment().items()
               if k.startswith(("CTI_", "OPENCTI_"))}
        env.update(HOME=directory, TMPDIR=directory, PATH="/usr/bin:/bin", LC_ALL="C")
        # Apply limits in a separate process, without changing the submitter.
        launcher = ("import os, resource, sys; "
                    "resource.setrlimit(resource.RLIMIT_FSIZE, (8193, 8193)); "
                    "os.execv(sys.argv[1], sys.argv[1:])")
        timeout = min(8, opts.timeout())
        proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", launcher, str(command), str(source)],
                                cwd=source, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.DEVNULL)
        try:
            status = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            fail("collector_timeout", f"{unit}: the collection hook exceeded its deadline")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        out.seek(0)
        data = out.read(8193)
        if status or len(data) > 8192:
            fail("collector_failed", f"{unit}: collector failed or exceeded 8192 bytes")
        return data.decode().split()


def reject_legacy_scripts(entries):
    for name, entry in entries.items():
        header = (entry.data or b"").partition(b"\n")[0]
        if name.lower().endswith((".pl", ".pm")) or (header.startswith(b"#!") and b"perl" in header.lower()):
            fail("legacy_helper_unavailable", f"Use a supported Python suite helper in place of {name}")


def resolve_plan(store, raw, image, early=(), late=(), *, trusted_legacy_options=False, generation=None,
                 native_only=False, stock_defaults=False, compile_profile=None, resource_profile=None,
                 regression_only=False, wrapper_platform=None, linux_toolchain=None, resource_policy=None,
                 git_source=None, source_review=None, source_unit=None, source_case=None, reviewed_collector_sha256=None):
    if reviewed_collector_sha256 is not None and (
            not linux_toolchain or not wrapper_platform or generation or git_source or source_review
            or early or late or reviewed_collector_sha256 != sha256(raw)):
        fail("linux_collector_review", "Review the exact Linux wrapper archive and omit all overrides")
    if resource_policy is None:
        _, resource_policy = load_config()
    if compile_profile is not None:
        compile_profile = cross_build(compile_profile)
    if resource_profile is not None:
        resource_profile = resources(resource_profile)
    if compile_profile is not None or resource_profile is not None:
        if trusted_legacy_options or stock_defaults:
            fail("incompatible_profile", "Worker profiles require literal native options")
        native_only = True
    if NATIVE_RELEASE and (trusted_legacy_options or stock_defaults):
        fail("legacy_options_unavailable", "This release requires literal native OpenCTI options")
    if sum(map(bool, (native_only, trusted_legacy_options, stock_defaults))) > 1:
        fail("mixed_options_readers", "Choose one options reader")
    entries = archive_entries(raw, allow_links=True)
    approved = None
    if source_review:
        if generation or git_source or trusted_legacy_options or stock_defaults:
            fail("mixed_git_sources", "Resolve one reviewed Git source using the native reader.")
        service, identifier = source_review
        raw, git_source, approved = service.repositories.materialize(identifier, entries, source_unit, source_case)
        entries = archive_entries(raw, allow_links=True)

    def retain(packet, plan):
        if git_source:
            if approved is not None:
                for test in plan["tests"]:
                    unit = test["unit"]
                    script = unit.startswith("ScriptSuites/") and unit in approved
                    if not script and approved.get(test["id"]) != unit:
                        fail("unreviewed_selection", "Select only cases enrolled from this Git review.")
            plan["git_source"] = git_source
        return pin_plan(store, packet, plan)

    if native_dsl.MANIFEST in entries:
        if regression_only:
            fail("unsupported_driver", "TM.py runs local regression packets. Use the DSL entry point for a DSL packet.")
        if (early or late or trusted_legacy_options or stock_defaults or native_only or generation is not None
                or {"run.opt", "extra.opt"} & entries.keys()):
            fail("mixed_dsl_options", "Use the DSL manifest without stock options or a Git overlay")
        if NATIVE_RELEASE:
            reject_legacy_scripts(entries)
        profile = resource_policy.effective(OPEN64_DSL)
        phase_settings = ({"default_timeout": resource_policy.dsl_default_timeout(profile),
                           "phase_limit": profile["phase_timeout_seconds"]} if profile else {})
        catalog = native_dsl.resolve(entries, **phase_settings)
        worker = native_dsl.worker_for(image, profile)
        if any(test["recipe"]["dsl"]["target"].startswith("linux/")
               and test["recipe"]["dsl"]["target"] != worker.platform for test in catalog["tests"]):
            fail("dsl_platform_mismatch", "The DSL CPU target must match the Local Docker worker platform")
        tools = sorted({path for test in catalog["tests"] for path in test["recipe"]["dsl"]["tools"]})
        native_dsl.check_worker(worker, tools)
        packet = pack(entries)
        plan = {"schema": native_dsl.PLAN, "image_id": image, "platform": worker.platform,
                "inputs_sha256": sha256(packet), "manifest_sha256": sha256(file_bytes(entries, native_dsl.MANIFEST)),
                **catalog}
        if profile is not None:
            plan["resources"] = profile
        return retain(packet, plan)
    native_only = not (trusted_legacy_options or stock_defaults)
    if not native_only and any(entry.link for entry in entries.values()):
        fail("native_link_profile", "Resolve packets containing declared links using native-only options")
    if generation is not None:
        service, plan_id = generation
        entries = archive_entries(pack(service.overlay(plan_id, entries)), allow_links=True)
    if native_only:
        reject_legacy_scripts(entries)
    qualification = None
    if regression_suite.MANIFEST in entries:
        if not native_only or resource_profile is not None:
            fail("incompatible_regression_suite", "Use native-only options and the registered regression worker")
        qualification = regression_suite.registration(entries, direct_linux=linux_toolchain is not None)
        if compile_profile is not None and (
                any("assembly" not in case for case in qualification["cases"].values())
                or any(qualification["worker"][key] != compile_profile[key] for key in ("compiler", "platform"))):
            fail("incompatible_regression_suite", "A cross-build profile must match the registered assembly-check worker")
    file_bytes(entries, "run.opt")
    packet = pack(entries)
    before = dict(setting(value, f"-px #{number}") for number, value in enumerate(early, 1))
    after = dict(setting(value, f"-x #{number}") for number, value in enumerate(late, 1))
    platform = (compile_profile or (qualification or {}).get("worker") or {}).get("platform")
    worker_profile = resource_policy.effective(platform=platform, explicit=resource_profile)
    if wrapper_platform:
        if not native_only or qualification or compile_profile or resource_profile:
            fail("wrapper_profile", "Use a native application or script packet")
        from .backends.docker import LIMITS
        worker_profile = resource_policy.effective(platform=wrapper_platform) or {
            **LIMITS, "platform": wrapper_platform, "phase_timeout_seconds": 25,
            "file_mib": 8, "tmpfs_mib": 64, "capture_mib": 8}
    worker_plan = {"image_id": image}
    if linux_toolchain is not None:
        if (image is not None or not native_only or compile_profile or
                not wrapper_platform and (not regression_only or not qualification or qualification["worker"].get("core_mib"))):
            fail("linux_profile", "Register a native regression suite or specify a wrapper platform")
        if wrapper_platform:
            worker_plan["linux_wrapper"] = True
        worker_plan["linux_toolchain"] = linux_toolchain
    if worker_profile is not None:
        worker_plan["resources"] = worker_profile
    if compile_profile is not None:
        worker_plan["compile_profile"] = compile_profile
    if qualification is not None:
        worker_plan["regression_worker"] = qualification["worker"]
    worker = worker_for(worker_plan, DockerWorker)
    if not trusted_legacy_options:
        primary = opt_assignments(entries, "run.opt")
        extra = opt_assignments(entries, "extra.opt")
    if native_only:
        reader_mode = NATIVE_OPTIONS
        customizable = [row["key"] for row in registry("options")["entries"]]
        defaults = {key: {"value": value, "origin": reader_mode} for key, value in OPEN64_DEFAULTS.items()}
        if wrapper_platform:
            from .worker_profiles import LINUX_ARCH
            defaults["CTI_TARGET_ARCH"] = {"value": LINUX_ARCH[wrapper_platform], "origin": "worker platform"}
        effective = {**defaults, **before, **primary, **extra}
    elif trusted_legacy_options:
        worker.preflight(uuid.uuid4().hex)
        reader_mode = "legacy_options"
        profile = read_stock_options(worker, packet, {key: item["value"] for key, item in before.items()},
                                     {key: item["value"] for key, item in after.items()}, reader_mode)
        effective = stock_layers(profile)
        customizable = profile["customizable"]
    else:
        worker.preflight(uuid.uuid4().hex)
        reader_mode = "literal_options"
        profile = read_stock_options(worker, packet, {}, {}, "defaults")
        effective = {**stock_layers(profile), **before, **primary, **extra}
        customizable = profile["customizable"]
    effective.update(after)

    def collect(unit, options):
        if linux_toolchain and wrapper_platform:
            opts = Options({"id": unit, "options": options})
            tests = opts.value("TESTS").split()
            selection = {"source": "TESTS"}
            collector = opts.value("SCRIPT_TEST_COLLECTION_HOOK")
            if collector:
                hook, = helper(collector, unit, native_only=True)
                entry = entries.get(hook.removeprefix(INPUT_ROOT + "/"))
                if not entry or entry.link or entry.data is None or not entry.mode & 0o111:
                    fail("collector_unavailable", f"{unit}: capture an executable script collection hook")
                selection["verify_hook"] = hook
                if not tests and reviewed_collector_sha256:
                    tests = discover_linux_scripts(entries, hook, unit, opts)
                    selection.update(source="reviewed-collector", archive_sha256=reviewed_collector_sha256)
            if not tests or len(tests) > 256 or len(set(tests)) != len(tests):
                fail("linux_script_selection", f"{unit}: pin unique case names in TESTS or review a collector")
            return {**selection, "tests": sorted(tests)}
        return collect_scripts(worker, packet, unit, options, native_only=native_only)

    catalog = RegressionCatalog(entries, effective, customizable, collect).resolve(regression_only=regression_only)
    if qualification is not None:
        regression_suite.attach(catalog, qualification)
    enrollment = service.check_promotion_comparisons(plan_id, catalog["tests"]) if generation is not None else {}
    if enrollment and not native_only:
        fail("enrollment_options", "Resolve direct Add tests generations with native options.")
    if enrollment:
        selected = [test for test in catalog["tests"] if test["id"] == enrollment["test"]]
        if len(selected) != 1 or selected[0].get("driver", "regression") != "regression":
            fail("enrollment_missing", "Select exactly one occurrence of the reviewed regression in this plan.")
        if not enrollment.get("contract"):
            fail("enrollment_unverified", "Review the direct upload again to pin its source and execution settings.")
        selected[0]["enrollment_contract"] = enrollment["contract"]
    if worker_profile is not None:
        for test in catalog["tests"]:
            test["phase_timeout_seconds"] = worker_profile["phase_timeout_seconds"]
    if compile_profile is not None:
        for test in catalog["tests"]:
            if test.get("driver", "regression") != "regression" or any(
                    source["frontend"] != "CC" for source in test.get("sources", ())):
                fail("compile_profile_unsupported", "The compile-only profile supports C regression cases")
            flags = f'-march={compile_profile["march"]} -mabi={compile_profile["abi"]} --sysroot={compile_profile["sysroot"]}'
            for key, value in {"CC": compile_profile["compiler"], "CC_OPTIONS": flags, "DATA_MODE": ""}.items():
                test["options"][key] = {"value": value, "origin": "pinned build profile"}
            test["compile_only"] = True
    if native_only:
        tools = set()
        for test in catalog["tests"]:
            recipe = build_recipe(test, entries, native_only=True)
            tools.update(recipe.get("tools", []))
        if linux_toolchain is not None:
            allowed = {"application", "script"} if wrapper_platform else {"regression"}
            for test in catalog["tests"]:
                if test.get("driver", "regression") not in allowed:
                    fail("linux_profile", "Keep regression and wrapper packets separate")
                if test.get("driver") == "application":
                    tools.add("/usr/bin/make")
        elif compile_profile is not None:
            build_preflight(worker, compile_profile, uuid.uuid4().hex)
        elif qualification is not None:
            regression_preflight(worker, qualification["worker"], uuid.uuid4().hex, sorted(tools))
        elif wrapper_platform:
            drivers = {test.get("driver") for test in catalog["tests"]}
            if not drivers <= {"application", "script"}:
                fail("wrapper_profile", "Keep registered regression plans separate from wrapper units")
            if "application" in drivers:
                application_preflight(worker, uuid.uuid4().hex)
            else:
                worker.verify_runtime()
        elif worker_profile and all(
                test.get("driver") == "application" for test in catalog["tests"]):
            application_preflight(worker, uuid.uuid4().hex)
        else:
            worker.preflight(uuid.uuid4().hex, native_only=True)
    if linux_toolchain is None and any(test.get("driver") == "application" for test in catalog["tests"]):
        code, _, state = worker.run(uuid.uuid4().hex, "make-probe", ["/usr/bin/make" if native_only else "/usr/bin/gmake", "--version"], [], timeout=5)
        if state != "exited" or code != 0:
            fail("application_make_unavailable", "The pinned application worker must provide GNU Make")
    schema = LOCAL_PLAN if any(test.get("driver") for test in catalog["tests"]) else PLAN
    plan = {"schema": schema, "image_id": image, "platform": worker.platform, "options_reader": reader_mode,
            "inputs_sha256": sha256(packet), "selection": {key: effective[key] for key in (
                "SELECTIONS", "TESTS", "SKIP_SELECTIONS") if key in effective}, **catalog}
    if linux_toolchain is not None:
        plan["linux_toolchain"] = linux_toolchain
        plan["linux_tools"] = sorted(tools)
        if wrapper_platform:
            plan["linux_wrapper"] = True
            compilers = {Options(t).value("CC", "/usr/bin/gcc") for t in catalog["tests"]}
            if len(compilers) != 1:
                fail("linux_profile", "Choose a single registered compiler for this wrapper plan")
            plan["linux_compiler"] = compilers.pop()
            worker_for({**plan, "resources": worker_profile})
    if qualification is not None:
        plan.update(regression_worker=qualification["worker"], platform=qualification["worker"]["platform"])
    if compile_profile is not None:
        plan.update(compile_profile=compile_profile, platform=compile_profile["platform"])
    if worker_profile is not None:
        plan["resources"] = worker_profile
    if generation is not None:
        plan["adoption_generation"] = generation[1]
        review = service.review(generation[1])
        plan["git_source"] = {"repository": "default", "revision": review["base_revision"],
                              "path": "cti_groups/" + review["unit"], "generation": generation[1]}
    return retain(packet, plan)


def pin_plan(store, packet, plan, *, records=()):
    encoded = canonical(plan)
    if len(encoded) > BINARY_LIMIT:
        fail("plan_too_large", "The resolved plan exceeds the local object limit")
    plan_id = sha256(encoded)
    batch = Batch()
    batch.data(encoded)
    packet_id = batch.data(packet)
    batch.add("pin", ["native-plan:" + plan_id], {"sha256": plan_id, "inputs_sha256": packet_id}, [packet_id])
    store.commit("native-plan:" + plan_id, [*batch.records, *records], batch.objects)
    return {"id": plan_id, **plan}


def retained_plan(store, plan_id, records=None):
    if not isinstance(plan_id, str) or not SHA256.fullmatch(plan_id):
        fail("invalid_plan_id", "Use the full SHA-256 plan ID returned by resolve")
    records = store.records() if records is None else records
    pin = next((row["data"] for row in records
                if row["kind"] == "pin" and row["key"] == ["native-plan:" + plan_id]), None)
    if pin is None:
        fail("unknown_plan", "No native plan is pinned under that ID")
    plan = json.loads(store.read_object(plan_id, max_bytes=BINARY_LIMIT))
    if plan.get("schema") not in (PLAN, LOCAL_PLAN, native_dsl.PLAN) or plan.get("inputs_sha256") != pin.get("inputs_sha256"):
        raise StoreError("pinned native plan identity does not match")
    return {"id": plan_id, **plan}


def require_runnable(plan):
    if (NATIVE_RELEASE and plan["schema"] != native_dsl.PLAN
            and plan.get("options_reader") != NATIVE_OPTIONS):
        fail("legacy_plan_unavailable", "Resolve this test packet again with native OpenCTI options")


def prepare(store, plan_id, run_key=None, rerun_of=None):
    plan = retained_plan(store, plan_id)
    require_runnable(plan)
    run_key = uuid.uuid4().hex if run_key is None else run_key
    if not RUN_KEY.fullmatch(run_key) or (rerun_of is not None and not RUN_KEY.fullmatch(rerun_of)):
        fail("invalid_run_key", "Use 1–64 letters, digits, underscores or hyphens for run keys")
    campaign = native_dsl.CAMPAIGN if plan["schema"] == native_dsl.PLAN else CAMPAIGN
    run_key_path = [campaign, run_key]
    run_id = identity("run", run_key_path)
    parent = None
    if rerun_of is not None:
        parent_path = [campaign, rerun_of]
        original = next((row["data"] for row in store.records()
                         if row["kind"] == "run" and row["key"] == parent_path), None)
        if run_key == rerun_of or original is None or original.get("native_plan_id") != plan_id:
            fail("rerun_plan_mismatch", "Rerun a different run key using its original pinned plan")
        parent = identity("run", parent_path)
    origin = plan.get("rerun_origin")
    if origin and rerun_of is None:
        parent = origin["run"]
    batch = Batch()
    label = "Native Open64 DSL" if campaign == native_dsl.CAMPAIGN else "Native regression plans"
    batch.add("campaign", [campaign], {"label": label, "group": "local-execution"})
    settings = plan.get("launch_settings", {})
    batch.add("run", run_key_path, {"label": run_key, "state": "planned", "totals": None,
                                   "native_plan_id": plan_id, "rerun_of": parent, **settings}, [plan_id])
    attempts = []
    for test in plan["tests"]:
        key = [*run_key_path, test["id"], "original"]
        batch.add("test", [campaign, test["id"]], {"label": test["id"]})
        batch.add("attempt", key, {"label": test["id"], "status": "planned", "category": "planned",
                                   "preservation": "unavailable", "native_plan_id": plan_id,
                                   "resolved_options": test["options"],
                                   **({"rerun_of_attempt": origin["attempt"]} if origin else {}),
                                   **({"launch_comparison": test["launch_comparison"]} if "launch_comparison" in test else {})},
                  [plan_id])
        attempts.append({"id": identity("attempt", key), "test": test["id"]})
    store.commit("native-prepare:" + run_key, batch.records)
    return {"run_key": run_key, "run_id": run_id, "plan_id": plan_id, "rerun_of": parent, "attempts": attempts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--config", type=Path, help="OpenCTI configuration file for new plans")
    actions = parser.add_subparsers(dest="action", required=True)
    resolve = actions.add_parser("resolve", help="resolve and pin a stock or Open64 DSL packet")
    resolve.add_argument("--archive", type=Path, required=True)
    resolve.add_argument("--image", required=True)
    resolve.add_argument("--git-input-root", type=Path)
    resolve.add_argument("--git-revision")
    resolve.add_argument("--git-input", action="append", default=[])
    resolve.add_argument("--compile-profile", type=Path)
    resolve.add_argument("--resource-profile", type=Path)
    resolve.add_argument("--early", default=[], action="append", metavar="NAME=VALUE")
    resolve.add_argument("--set", dest="late", default=[], action="append", metavar="NAME=VALUE")
    reader = resolve.add_mutually_exclusive_group()
    reader.add_argument("--trusted-legacy-options", action="store_true")
    reader.add_argument("--native-only", action="store_true", help="explicitly select the default native options reader")
    reader.add_argument("--stock-defaults", action="store_true",
                        help="read historical stock defaults with the legacy option reader")
    resolve.add_argument("--adoption-config", type=Path)
    resolve.add_argument("--source-review", help="Git source review enrolled in Add tests")
    resolve.add_argument("--source-case", help="Select a standalone regression from a large source directory")
    resolve.add_argument("--source-unit", help="Limit the saved Git subtree to one CTI unit")
    resolve.add_argument("--generation", help="explicitly selected ready Git adoption plan ID")
    for name in ("show", "prepare"):
        action = actions.add_parser(name)
        action.add_argument("plan_id")
        if name == "prepare":
            action.add_argument("--run-key")
            action.add_argument("--rerun-of", metavar="RUN_KEY")
    args = parser.parse_args(argv)
    store = Store(args.state_dir)
    try:
        if args.action == "resolve":
            if (bool(args.adoption_config) != bool(args.generation or args.source_review)
                    or (args.generation and args.source_review) or ((args.source_unit or args.source_case) and not args.source_review)):
                fail("invalid_generation", "Pair an adoption configuration with one generation or source review.")
            adoption = load_adoption_config(args.adoption_config, offline=bool(args.source_review))[0] if args.adoption_config else None
            generation = (adoption, args.generation) if args.generation else None
            source_review = (adoption, args.source_review) if args.source_review else None
            git_source = None
            raw = read_regular(args.archive)
            if args.git_input_root or args.git_revision or args.git_input:
                if not (args.git_input_root and args.git_revision and args.git_input):
                    fail("invalid_git_inputs", "Supply the Git input root, exact revision and tracked input paths")
                git_source = {"repository": sha256(str(args.git_input_root.resolve()).encode()),
                              "revision": args.git_revision, "paths": args.git_input}
                raw = pack(capture_git_inputs(args.git_input_root, args.git_revision, args.git_input,
                                              archive_entries(raw, allow_links=True)))
            _, policy = load_config(args.config)
            result = resolve_plan(store, raw, args.image, args.early, args.late, resource_policy=policy,
                                  trusted_legacy_options=args.trusted_legacy_options, generation=generation,
                                  git_source=git_source, source_review=source_review, source_unit=args.source_unit,
                                  source_case=args.source_case,
                                  native_only=args.native_only, stock_defaults=args.stock_defaults,
                                  compile_profile=load_profile(args.compile_profile, "compile") if args.compile_profile else None,
                                  resource_profile=load_profile(args.resource_profile, "resources") if args.resource_profile else None)
        elif args.action == "show":
            result = retained_plan(store, args.plan_id)
        else:
            result = prepare(store, args.plan_id, args.run_key, args.rerun_of)
    except (ResolutionError, WorkerError, StoreError, OSError, ValueError, tarfile.TarError) as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "native_catalog_unavailable"),
                                    "message": str(exc)}}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
