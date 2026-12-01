"""Resolve and retain native regression plans without launching tests."""

import argparse
import json
from pathlib import Path
import re
import sys
import tarfile
from tempfile import TemporaryDirectory
import uuid

from .adapters.regression_catalog import GLOBAL, RegressionCatalog, ResolutionError, fail, opt_assignments, setting
from .backends.docker import DockerWorker, PLATFORM, WorkerError
from .catalog import identity
from .ingest import BINARY_LIMIT, Batch
from .records import SHA256, StoreError
from .snapshots import INPUT_ROOT, archive_entries, file_bytes, pack, read_regular
from .store import Store, canonical, sha256

PLAN = "opencti.native-regression-plan/v1"
CAMPAIGN = "native-regression-plans"
RUN_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
READER = Path(__file__).with_name("adapters") / "legacy_options.pl"
READ_OPTIONS = f"""\
mkdir -p {INPUT_ROOT}
tar --no-same-owner -xf /cti-options/inputs.tar -C {INPUT_ROOT}
export CTI_HOME=/opt/cti LC_ALL=C
exec /usr/bin/perl /cti-options/reader.pl
"""


def read_stock_options(worker, packet, early, late, mode):
    """Evaluate stock configuration in a disposable local container with a read-only input mount."""
    owner = uuid.uuid4().hex
    with TemporaryDirectory(prefix="opencti-options-") as directory:
        root = Path(directory).resolve()
        (root / "inputs.tar").write_bytes(packet)
        (root / "reader.pl").write_bytes(READER.read_bytes())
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


def resolve_plan(store, raw, image, early=(), late=(), *, trusted_legacy_options=False):
    entries = archive_entries(raw)
    file_bytes(entries, "run.opt")
    packet = pack(entries)
    before = dict(setting(value, f"-px #{number}") for number, value in enumerate(early, 1))
    after = dict(setting(value, f"-x #{number}") for number, value in enumerate(late, 1))
    worker = DockerWorker(image)
    if not trusted_legacy_options:
        primary = opt_assignments(entries, "run.opt")
        extra = opt_assignments(entries, "extra.opt")
    worker.preflight(uuid.uuid4().hex)
    if trusted_legacy_options:
        reader_mode = "legacy_options"
        profile = read_stock_options(worker, packet, {key: item["value"] for key, item in before.items()},
                                     {key: item["value"] for key, item in after.items()}, reader_mode)
        effective = stock_layers(profile)
    else:
        reader_mode = "literal_options"
        profile = read_stock_options(worker, packet, {}, {}, "defaults")
        effective = {**stock_layers(profile), **before, **primary, **extra}
    effective.update(after)
    catalog = RegressionCatalog(entries, effective, profile["customizable"]).resolve()
    plan = {"schema": PLAN, "image_id": image, "platform": PLATFORM, "options_reader": reader_mode,
            "inputs_sha256": sha256(packet), "selection": {key: effective[key] for key in (
                "SELECTIONS", "TESTS", "SKIP_SELECTIONS") if key in effective}, **catalog}
    encoded = canonical(plan)
    if len(encoded) > BINARY_LIMIT:
        fail("plan_too_large", "The resolved plan exceeds the local object limit")
    plan_id = sha256(encoded)
    batch = Batch()
    batch.data(encoded)
    packet_id = batch.data(packet)
    batch.add("pin", ["native-plan:" + plan_id], {"sha256": plan_id, "inputs_sha256": packet_id}, [packet_id])
    store.commit("native-plan:" + plan_id, batch.records, batch.objects)
    return {"id": plan_id, **plan}


def retained_plan(store, plan_id):
    if not isinstance(plan_id, str) or not SHA256.fullmatch(plan_id):
        fail("invalid_plan_id", "Use the full SHA-256 plan ID returned by resolve")
    pin = next((row["data"] for row in store.records()
                if row["kind"] == "pin" and row["key"] == ["native-plan:" + plan_id]), None)
    if pin is None:
        fail("unknown_plan", "No native plan is pinned under that ID")
    plan = json.loads(store.read_object(plan_id, max_bytes=BINARY_LIMIT))
    if plan.get("schema") != PLAN or plan.get("inputs_sha256") != pin.get("inputs_sha256"):
        raise StoreError("pinned native plan identity does not match")
    return {"id": plan_id, **plan}


def prepare(store, plan_id, run_key=None, rerun_of=None):
    plan = retained_plan(store, plan_id)
    run_key = uuid.uuid4().hex if run_key is None else run_key
    if not RUN_KEY.fullmatch(run_key) or (rerun_of is not None and not RUN_KEY.fullmatch(rerun_of)):
        fail("invalid_run_key", "Use 1–64 letters, digits, underscores or hyphens for run keys")
    run_key_path = [CAMPAIGN, run_key]
    run_id = identity("run", run_key_path)
    parent = None
    if rerun_of is not None:
        parent_path = [CAMPAIGN, rerun_of]
        original = next((row["data"] for row in store.records()
                         if row["kind"] == "run" and row["key"] == parent_path), None)
        if run_key == rerun_of or original is None or original.get("native_plan_id") != plan_id:
            fail("rerun_plan_mismatch", "Rerun a different run key using its original pinned plan")
        parent = identity("run", parent_path)
    batch = Batch()
    batch.add("campaign", [CAMPAIGN], {"label": "Native regression plans", "group": "local-execution"})
    batch.add("run", run_key_path, {"label": run_key, "state": "planned", "totals": None,
                                   "native_plan_id": plan_id, "rerun_of": parent}, [plan_id])
    attempts = []
    for test in plan["tests"]:
        key = [*run_key_path, test["id"], "original"]
        batch.add("test", [CAMPAIGN, test["id"]], {"label": test["id"]})
        batch.add("attempt", key, {"label": test["id"], "status": "planned", "category": "planned",
                                   "preservation": "unavailable", "native_plan_id": plan_id,
                                   "resolved_options": test["options"]}, [plan_id])
        attempts.append({"id": identity("attempt", key), "test": test["id"]})
    store.commit("native-prepare:" + run_key, batch.records)
    return {"run_key": run_key, "run_id": run_id, "plan_id": plan_id, "rerun_of": parent, "attempts": attempts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    resolve = actions.add_parser("resolve", help="resolve and pin a regression packet")
    resolve.add_argument("--archive", type=Path, required=True)
    resolve.add_argument("--image", required=True)
    resolve.add_argument("--early", default=[], action="append", metavar="NAME=VALUE")
    resolve.add_argument("--set", dest="late", default=[], action="append", metavar="NAME=VALUE")
    resolve.add_argument("--trusted-legacy-options", action="store_true")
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
            result = resolve_plan(store, read_regular(args.archive), args.image, args.early, args.late,
                                  trusted_legacy_options=args.trusted_legacy_options)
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
