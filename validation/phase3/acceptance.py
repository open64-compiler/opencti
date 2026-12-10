"""Qualify the scoped native Open64 CPU campaign and reversible routing."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti import campaign_routes as routes
from cti.backends.docker import DockerWorker
from cti.catalog import Catalog
from cti.native_catalog import prepare, resolve_plan
from cti.native_harness import execute
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical, sha256
from validation.phase2.check_p2_01 import inventory
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke
from validation.phase3.check_p3_02 import NORMAL, fixture, write

MILESTONES = {
    "P3-01": "check_p3_01.py", "P3-02": "check_p3_02.py", "P3-03": "check_p3_03.py",
    "P3-04/P3-05": "check_p3_04_05.py", "P3-06": "check_p3_06.py",
}


def run_checks(output, image, application_image):
    artifacts = {}
    for milestone, filename in MILESTONES.items():
        location = output / filename.removesuffix(".py")
        argv = [sys.executable, "-B", str(ROOT / "validation/phase3" / filename), "--output", str(location)]
        if milestone != "P3-06":
            argv.extend(["--image", application_image if milestone == "P3-04/P3-05" else image])
        print(f"Running {milestone}", flush=True)
        process = subprocess.run(argv, cwd=ROOT, capture_output=True, timeout=600)
        log = location.with_suffix(".log")
        log.write_bytes(process.stdout + process.stderr)
        require(process.returncode == 0, f"{milestone} exited {process.returncode}; see {log}")
        receipt = location / "receipt.json"
        artifacts[milestone] = {"argv": argv, "returncode": 0, "receipt": str(receipt), "sha256": sha256(receipt.read_bytes())}
    return artifacts


def qualification_packet():
    raw, reference = fixture()
    entries = archive_entries(raw)
    entries["run.opt"] = entries["run.opt"]._replace(data=entries["run.opt"].data +
                                                     b'export TESTS="a_pass.c b_neg_compile.c e_bad_run.c i_diff.c"\n')
    entries[f"groups/{NORMAL}/Src/a_pass.tmconfig"] = Entry(0o644, b"CC_OPTIONS=-DP3_SHADOW=1\n")
    return pack(entries), reference


def run_routing(output, image):
    output.mkdir(mode=0o700)
    worker = DockerWorker(image)
    worker.preflight("p307-qualification")
    before = inventory()
    packet, reference = qualification_packet()
    archive = output / "packet.tar"
    archive.write_bytes(packet)
    shadow = Store.create(output / "native-shadow")
    plan = resolve_plan(shadow, packet, image, stock_defaults=True)
    prepare(shadow, plan["id"], "shadow")
    native = execute(shadow, "shadow")
    stock, artifacts = routes.stock_run(worker, packet)
    stock_root = output / "legacy-shadow"
    stock_root.mkdir()
    for name, raw in artifacts.items():
        (stock_root / name).write_bytes(raw)
    expected = {NORMAL + "/e_bad_run.c": "P0-D02 documented false pass corrected by the observed zero exit"}
    report = routes.build_shadow_report(shadow, plan, "shadow", native, stock, expected)
    require(len(report) == 4 and len({row["legacy_identity"] for row in report}) == 4, str(report))
    require(all(row["disposition"] != "unreviewed" for row in report), str(report))
    require(all(flag["legacy"] and flag["native"] for row in report for flag in row["effective_flags"].values()), str(report))
    require(sum(len(row["effective_flags"]) for row in report) == 1, "comparison did not observe the injected compiler flag")
    correction = next(row for row in report if row["test"] in expected)
    require((correction["native_tag"], correction["legacy_tag"]) == ("ExecBadPass", "SuccessExec"), str(correction))
    require(native["totals"] == [4, 2, 2] and sha256(archive.read_bytes()) == plan["inputs_sha256"],
            "shadow results do not match their pinned packet")
    for path in reference.digests:
        reference.read(path)
    config = output / "private-routes.json"
    initial = {"schema": routes.SCHEMA, "campaign": routes.NAME, "units": plan["units"], "default": "legacy", "release": None}
    atomic_write(config, canonical(initial), mode=0o600)
    primary = Store.create(output / "primary")
    compatibility = routes.dispatch(routes.load_routes(config), primary, archive, image, "compatibility")
    require(compatibility["runner"] == "legacy", "initial route replaced legacy without approval")
    require(not primary.records(), "the compatibility route wrote native plan or promotion state")
    require(routes.decide(initial, plan["units"], image, plan["id"], "native")["runner"] == "native",
            "explicit local native test route is unavailable")
    unavailable = {name: routes.decide(initial, [], None, None, capability=name) for name in routes.PREREQUISITES}
    require(all(r["state"] == "unavailable" and r["totals"] is None for r in unavailable.values()),
            "an unavailable external capability returned a result")
    receipt = output / "disposable-routing-approval-control.json"
    qualified = {"schema": routes.RELEASE, "campaign": routes.NAME, "units": sorted(plan["units"]), "plan": plan["id"],
                 "image": image, "qualified": True, "authority": routes.WRITER}
    write(receipt, qualified)
    try:
        routes.set_default(config, "native", receipt)
    except ValueError:
        pass
    else:
        raise RuntimeError("native default was accepted without a named approval")
    local = routes.set_default(config, "native", receipt, "disposable validation owner")
    require(routes.decide(local, ["Regression/Other"], image, plan["id"])["runner"] == "legacy"
            and routes.decide(local, plan["units"], image, "0" * 64)["runner"] == "legacy",
            "unreviewed unit or changed input escaped the scoped native default")
    result = routes.dispatch(local, primary, archive, image, "native-primary")
    require(result["runner"] == "native" and result["run"]["totals"] == native["totals"], str(result))
    previous = primary.records()
    item = next(row for row in result["run"]["attempts"] if row["test"].endswith("i_diff.c"))
    first_catalog = Catalog(primary)
    _, original_bundle = first_catalog.replay.bundle(item["id"], first_catalog.portable[item["id"]])
    reverted = routes.set_default(config, "legacy")
    require(routes.decide(reverted, plan["units"], image, plan["id"])["runner"] == "legacy", "rollback did not restore stock routing")
    compatibility_after = routes.dispatch(reverted, primary, archive, image, "after-rollback")
    require(compatibility_after["legacy_results"] == compatibility["legacy_results"] and primary.records() == previous,
            "route rollback changed history or the compatibility result")
    backup = primary.export(output / "restore")
    backup.recover()
    restored = Catalog(backup)
    _, restored_bundle = restored.replay.bundle(item["id"], restored.portable[item["id"]])
    require(original_bundle == restored_bundle and backup.records() == previous, "routing rollback altered retained history")
    bundle = output / "rollback-replay.zip"
    bundle.write_bytes(restored_bundle)
    registry = output / "private-sessions"
    session = json.loads(invoke(registry, "open", "--bundle", bundle, "--no-attach", "--json"))["session_id"]
    try:
        invoke(registry, "phase", session, "compile")
        invoke(registry, "phase", session, "run")
        invoke(registry, "phase", session, "compare", expect=1)
    finally:
        invoke(registry, "remove", session)
    require(before == inventory(), "routing and rollback leaked Docker resources")
    receipt = output / "qualification.json"
    write(receipt, qualified)
    return {"comparison": report, "stock_summary": sha256(artifacts["summary.log"]), "native_run": native,
            "legacy_history_retained": True, "replay_after_rollback": True, "final_default": reverted["default"],
            "qualified": qualified, "qualification_receipt": str(receipt), "prerequisites": unavailable}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="pinned local Open64 linux/amd64 image")
    parser.add_argument("--application-image", help="optional derived image with the stock GNU Make pathname")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep acceptance output outside the checkout")
    output.mkdir(mode=0o700)
    before = inventory()
    milestone = run_checks(output, args.image, args.application_image or args.image)
    print("Running P3-07 shadow comparison and reversible routing", flush=True)
    routing = run_routing(output / "p307", args.image)
    require(inventory() == before, "Phase 3 acceptance left Docker resources")
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    summary = {"schema": "opencti.phase3-acceptance/v1", "checked_at": datetime.now(timezone.utc).isoformat(),
               "implementation_revision": revision, "host": platform.platform(),
               "runtime": {"image": args.image, "application_image": args.application_image or args.image, "platform": "linux/amd64"},
               "milestones": milestone, "routing": routing, "docker_inventory_restored": True,
               "technical_checks_passed": True, "production_default_changed": False, "g3_owner_approval": "pending"}
    write(output / "summary.json", summary)
    print(output / "summary.json")


if __name__ == "__main__":
    main()
