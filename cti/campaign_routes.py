"""Choose and run the qualified local CPU campaign or its stock compatibility route."""

import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import uuid

from .adapters.regression_catalog import ResolutionError, raw_option
from .adoption import private_json
from .backends.docker import DockerWorker
from .ingest import archive_files
from .native_catalog import prepare, resolve_plan
from .native_harness import execute
from .records import SHA256
from .snapshots import INPUT_ROOT, archive_entries, pack, read_regular
from .store import Store, atomic_write, canonical, sha256

SCHEMA = "opencti.local-cpu-campaign/v1"
RELEASE = "opencti.local-cpu-qualification/v1"
NAME = "local-open64-cpu"
UNIT = re.compile(r"(?:Regression|Applications|ScriptSuites)(?:/[A-Za-z0-9_+.-]+)+")
WRITER = {"enrollment": "git", "annotations": "primary", "baseline_promotion": "git", "publication": "git"}
PREREQUISITES = {
    "perennial": "Perennial TESTC++ suite",
    "roguewave": "RogueWave headers and libraries",
    "vendor-sdk": "vendor compiler SDK and compatible runtime",
    "utm-hardware": "UTM target and a qualified physical performance environment",
}
STOCK = f"""\
export CTI_HOME=/opt/cti LC_ALL=C
mkdir -p {INPUT_ROOT}
tar --no-same-owner -xf /cti-input/inputs.tar -C {INPUT_ROOT}
extra=()
if test -f {INPUT_ROOT}/extra.opt; then extra=(-xf {INPUT_ROOT}/extra.opt); fi
/usr/bin/python3 /opt/cti/bin/TM.py -nod -nomail -f {INPUT_ROOT}/run.opt "${{extra[@]}}" \\
 -x CTI_GROUPS={INPUT_ROOT}/groups -x CLEAN=false -x SEND_LOG=false -x CTI_REPORT_PASSES=true \\
 -w /tmp/tm-work -l /cti-output/summary.log run
find /tmp/tm-work -type f '(' -name '*.result' -o -name '*.sh' -o -name '*.env' -o -name '*.out' -o -name 'compare.results' ')' \\
 -size -128k -print0 | tar --null -T - -cf /cti-output/results.tar
"""


def load_routes(path):
    config = private_json(path, 64 * 1024)
    if (not isinstance(config, dict) or set(config) != {"schema", "campaign", "units", "default", "release"}
            or config["schema"] != SCHEMA or config["campaign"] != NAME or config["default"] not in ("legacy", "native")
            or not isinstance(config["units"], list) or not config["units"]
            or any(not isinstance(unit, str) or not UNIT.fullmatch(unit) or any(part in (".", "..") for part in unit.split("/"))
                   for unit in config["units"]) or len(set(config["units"])) != len(config["units"])):
        raise ValueError("Invalid private routing configuration for the local Open64 CPU campaign")
    record = config["release"]
    if record is not None and (
            not isinstance(record, dict) or set(record) != {"sha256", "owner", "image", "plan"}
            or not isinstance(record["sha256"], str) or not SHA256.fullmatch(record["sha256"])
            or not isinstance(record["plan"], str) or not SHA256.fullmatch(record["plan"])
            or not isinstance(record["image"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", record["image"])
            or not isinstance(record["owner"], str) or not record["owner"].strip()):
        raise ValueError("Invalid native-route release record")
    if config["default"] == "native" and record is None:
        raise ValueError("The native default requires a recorded campaign approval")
    return config


@contextmanager
def routing_lock(path):
    with path.with_name(path.name + ".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def decide(config, units, image, plan, requested=None, capability=None):
    if capability is not None:
        if capability not in PREREQUISITES:
            raise ValueError("Unknown optional campaign capability")
        return {"state": "unavailable", "capability": capability, "required": PREREQUISITES[capability], "totals": None}
    eligible = bool(units) and set(units) <= set(config["units"])
    if requested not in (None, "legacy", "native"):
        raise ValueError("Expected the legacy route or an explicit native opt-in")
    release = config["release"]
    approved = eligible and release is not None and release["image"] == image and release["plan"] == plan
    if requested == "native" and not eligible:
        raise ValueError("The selected units are outside the local native campaign")
    runner = requested or (config["default"] if approved else "legacy")
    return {"state": "available", "campaign": NAME, "runner": runner, "eligible": eligible,
            "authority": dict(WRITER), "reason": "explicit" if requested else "approved_default" if approved else "legacy_default"}


def set_default(path, runner, receipt=None, owner=None):
    with routing_lock(path):
        config = load_routes(path)
        if runner == "native":
            if not isinstance(owner, str) or not owner.strip() or receipt is None:
                raise ValueError("Selecting the native default requires a named approval and a qualification receipt")
            raw = read_regular(receipt, 512 * 1024)
            result = json.loads(raw)
            if (result.get("schema") != RELEASE or result.get("campaign") != NAME or result.get("qualified") is not True
                    or result.get("units") != sorted(config["units"])
                    or not isinstance(result.get("plan"), str) or not SHA256.fullmatch(result["plan"])
                    or not isinstance(result.get("image"), str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", result["image"])):
                raise ValueError("The qualification does not cover this exact campaign and runtime")
            config["release"] = {"sha256": sha256(raw), "owner": owner.strip(), "image": result["image"], "plan": result["plan"]}
        elif runner != "legacy":
            raise ValueError("Expected the legacy or native default")
        config["default"] = runner
        atomic_write(path, canonical(config), mode=0o600)
        return config


def stock_run(worker, packet):
    """Capture stock results in a disposable workspace using the native input bytes."""
    with TemporaryDirectory(prefix="opencti-stock-campaign-") as folder:
        root = Path(folder).resolve()
        incoming, returned = root / "inputs", root / "outputs"
        incoming.mkdir(mode=0o700)
        returned.mkdir(mode=0o700)
        (incoming / "inputs.tar").write_bytes(packet)
        code, stdout, state = worker.run(uuid.uuid4().hex, "campaign-stock", ["/bin/bash", "-euo", "pipefail", "-c", STOCK],
                                         [(incoming, "/cti-input", True), (returned, "/cti-output", False)], timeout=60)
        if code != 0 or state != "exited":
            raise ValueError(f"The stock campaign did not complete ({state}, exit {code})")
        raw = read_regular(returned / "results.tar")
        log = read_regular(returned / "summary.log")
    files = {name.split("tm-work/", 1)[1]: data for name, data in archive_files(raw).items() if "tm-work/" in name}
    return files, {"summary.log": log, "launcher.log": stdout, "results.tar": raw}


def stock_names(test, files):
    unit, name = test["unit"], test["name"]
    stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0] if "." in name else name
    if test.get("driver") == "script" and f"{unit}/{name}/{stem}.result" in files:
        return f"{unit}/{name}/{stem}", stem
    return f"{unit}/{stem}", stem


def build_shadow_report(store, plan, run_key, native, stock, dispositions=None):
    from .catalog import Catalog, identity
    catalog = Catalog(store)
    attempts = {row["test"]: row for row in native["attempts"]}
    dispositions = dispositions or {}
    observations = {identity("attempt", entry["key"]): entry["data"] for entry in store.records()
                    if entry["kind"] == "attempt" and "native_result" in entry["data"]}
    report = []
    for test in plan["tests"]:
        label = test["id"]
        prefix, stem = stock_names(test, stock)
        row = attempts[label]
        fields = observations[row["id"]]
        artifact = {file["path"]: file["sha256"] for file in catalog.manifests[row["id"]]["entries"]}
        stock_artifact = {name.removeprefix(prefix.rsplit("/", 1)[0] + "/"): sha256(data) for name, data in stock.items()
                          if name.startswith(prefix.rsplit("/", 1)[0] + "/") and "/" not in name.removeprefix(prefix.rsplit("/", 1)[0] + "/")}
        old = stock.get(prefix + ".result", b"").decode().strip()
        new = row["tag"]
        flag_comparisons = {}
        if test.get("driver", "regression") == "regression":
            stock_env = stock.get(prefix + ".env", b"")
            native_compile = [step["argv"] for phase in fields["native_result"]["phases"] if phase["phase"] == "compile"
                              for step in phase["steps"]]
            for flag in raw_option(test["options"], "CC_OPTIONS").split():
                flag_comparisons[flag] = {"legacy": flag.encode() in stock_env,
                                          "native": any(flag in command for command in native_compile)}
        output = stem + ".out"
        comparable = {name: artifact[name] == stock_artifact[name] for name in (output,) if name in artifact and name in stock_artifact}
        stock_recipes = {name: stock_artifact[name] for name in (
            stem + ".env", stem + ".compile.sh", stem + ".link.sh", stem + ".run.sh") if name in stock_artifact}
        status = "match" if old == new and all(comparable.values()) else dispositions.get(label, "unreviewed")
        report.append({"test": label, "legacy_identity": prefix, "legacy_tag": old, "native_tag": new,
                       "native_status": row["status"], "native_argv": [phase["steps"] for phase in fields["native_result"]["phases"]],
                       "artifact_match": comparable, "native_artifacts": artifact, "legacy_artifacts": stock_artifact,
                       "legacy_recipes": stock_recipes,
                       "effective_flags": flag_comparisons, "baseline_sha256": fields.get("native_replay", {}).get("baseline_sha256"),
                       "run_key": run_key, "disposition": status})
    return report


def dispatch(config, store, archive, image, run_key, requested=None, *, native_only=False):
    worker = DockerWorker(image)
    packet = pack(archive_entries(read_regular(archive)))
    plan = None
    if native_only:
        if requested == "legacy":
            raise ValueError("Select the native route with the Python-only profile")
        plan = resolve_plan(store, packet, image, native_only=True)
    else:
        worker.preflight("cpu-campaign-route")
        if requested == "native" or requested is None and config["default"] == "native":
            try:
                plan = resolve_plan(store, packet, image, stock_defaults=True)
            except ResolutionError:
                if requested == "native":
                    raise
    route = decide(config, plan["units"] if plan else [], image, plan["id"] if plan else None, requested)
    if route["runner"] == "native":
        prepare(store, plan["id"], run_key)
        return {**route, "run": execute(store, run_key)}
    if native_only:
        raise ValueError("Use --route native for this Python-only plan until its exact campaign and image are approved")
    files, retained = stock_run(worker, packet)
    return {**route, "legacy_results": {path[:-7]: raw.decode().strip() for path, raw in files.items() if path.endswith(".result")},
            "compatibility_summary": retained["summary.log"].decode(errors="replace")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--state-dir", type=Path, required=True)
    run.add_argument("--archive", type=Path, required=True)
    run.add_argument("--image", required=True)
    run.add_argument("--run-key", required=True)
    run.add_argument("--route", choices=("legacy", "native"))
    run.add_argument("--native-only", action="store_true", help="dispatch a Python-only plan without a compatibility fallback")
    probe = commands.add_parser("prerequisite")
    probe.add_argument("capability", choices=sorted(PREREQUISITES))
    change = commands.add_parser("set-default")
    change.add_argument("runner", choices=("legacy", "native"))
    change.add_argument("--qualification", type=Path)
    change.add_argument("--approved-by")
    args = parser.parse_args(argv)
    try:
        if args.command == "set-default":
            result = set_default(args.config, args.runner, args.qualification, args.approved_by)
        else:
            config = load_routes(args.config)
            if args.command == "prerequisite":
                result = decide(config, [], None, None, capability=args.capability)
            else:
                result = dispatch(config, Store(args.state_dir), args.archive, args.image, args.run_key, args.route,
                                  native_only=args.native_only)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
