"""Qualify the Open64 CPU pilot without either a Perl interpreter or Test Manager."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti import campaign_routes
from cti.catalog import Catalog
from cti.native_catalog import NATIVE_OPTIONS, resolve_plan
from cti.replay import Replay
from cti.schedule import WEEKDAYS, preview, run_due
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, atomic_write, canonical, sha256
from validation.phase2.check_p2_03 import require
from validation.phase2.check_p2_05 import invoke, phases
from validation.phase3.acceptance import qualification_packet
from validation.phase3.check_p3_02 import NORMAL
from validation.phase6.docker_inventory import inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="pinned local linux/amd64 image without Perl or /opt/cti")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    docker = DockerWorker(args.image)
    docker.verify_runtime()
    before = inventory()
    command = ["/bin/bash", "-ec", "! command -v perl && ! test -e /usr/bin/perl && ! test -e /opt/cti"]
    code, _, state = docker.run("phase6-native-profile", "without-perl", command, [], timeout=5)
    require((code, state) == (0, "exited"), "the runtime still supplies Perl or stock Test Manager")

    packet, _ = qualification_packet()
    entries = archive_entries(packet)
    normal = f"groups/{NORMAL}"
    entries[f"{normal}/Src/a_pass.c"] = Entry(0o644, b'#include <stdio.h>\nint main(void) { puts("native result"); return 0; }\n')
    path = f"{normal}/Src/a_pass.tmconfig"
    entries[path] = entries[path]._replace(data=entries[path].data + b"OUTPUT_COMPARE=true\n")
    entries[f"{normal}/Masters/a_pass.out"] = Entry(0o644, b"native   result  \n")
    packet = pack(entries)
    archive = output / "input.tar"
    archive.write_bytes(packet)
    store = Store.create(output / "state")
    plan = resolve_plan(store, archive.read_bytes(), args.image, native_only=True)
    require(plan["options_reader"] == NATIVE_OPTIONS, "the resolver selected the stock options reader")
    initial_route = {"schema": campaign_routes.SCHEMA, "campaign": campaign_routes.NAME,
                     "units": [NORMAL], "default": "legacy", "release": None}
    result = campaign_routes.dispatch(initial_route, store, archive, args.image, "perl-free-open64",
                                      "native", native_only=True)
    require(result["runner"] == "native", "the local campaign selected the stock route")
    run = result["run"]
    expected = {"a_pass.c": "SuccessExec", "b_neg_compile.c": "SuccessExec",
                "e_bad_run.c": "ExecBadPass", "i_diff.c": "DiffPgmOut"}
    require({item["test"].rsplit("/", 1)[1]: item["tag"] for item in run["attempts"]} == expected, str(run))
    require(not list((store.root / "native-work").iterdir()), "the execution spool was retained")
    initial = store.records()
    route_path, approval = output / "disposable-routes.json", output / "disposable-routing-approval.json"
    atomic_write(route_path, canonical(initial_route), mode=0o600)
    atomic_write(approval, canonical({"schema": campaign_routes.RELEASE, "campaign": campaign_routes.NAME,
                                      "units": [NORMAL], "plan": plan["id"], "image": args.image, "qualified": True}),
                 mode=0o600)
    switched = campaign_routes.set_default(route_path, "native", approval, "disposable qualification owner")
    require(campaign_routes.decide(switched, [NORMAL], args.image, plan["id"])["runner"] == "native",
            "the qualified plan was not eligible for the native default")
    require(campaign_routes.decide(switched, [NORMAL], args.image, "0" * 64)["runner"] == "legacy",
            "an unreviewed plan used the native default")
    reverted = campaign_routes.set_default(route_path, "legacy")
    require(campaign_routes.decide(reverted, [NORMAL], args.image, plan["id"])["runner"] == "legacy"
            and store.records() == initial, "route rollback altered stored results")
    restored = store.export(output / "restored")
    restored.recover()
    archive.rename(output / "input-relocated.tar")
    case = next(item for item in run["attempts"] if item["test"].endswith("i_diff.c"))
    catalog = Catalog(restored)
    _, raw = Replay(restored, None).bundle(case["id"], catalog.portable[case["id"]])
    bundle = output / "retained-mismatch.zip"
    bundle.write_bytes(raw)
    sessions = output / "sessions"
    session = json.loads(invoke(sessions, "open", "--bundle", bundle, "--no-attach", "--json"))["session_id"]
    try:
        phases(sessions, session, 1)
    finally:
        invoke(sessions, "remove", session)
    require(inventory() == before and restored.records() == initial, "execution or replay changed evidence or leaked resources")
    clock = datetime.now(timezone.utc).astimezone(ZoneInfo("America/Los_Angeles"))
    rules = [{"name": "open64-pilot", "plan": plan["id"], "weekdays": list(WEEKDAYS), "at": "00:00"}]
    observation = preview(store, rules, clock)
    require(observation[0]["due"] and observation[0]["state"] is None and store.records() == initial,
            "schedule preview created a Test Manager run")
    dispatched = run_due(store, rules, clock)
    require(dispatched[0]["state"] == "completed" and dispatched[0]["totals"] == run["totals"], str(dispatched))
    checkpoint = store.records()
    require(run_due(store, rules, clock) == dispatched and store.records() == checkpoint and inventory() == before,
            "repeated scheduling changed the run or leaked resources")
    receipt = {"checked_at": datetime.now(timezone.utc).isoformat(), "image": args.image,
               "perl_available": False, "test_manager_available": False, "plan": plan["id"], "run": run,
               "bundle_sha256": sha256(raw), "archive_only_replay": "compile=0 run=0 compare=1",
               "whitespace_insensitive_comparison": True, "docker_resources_reconciled": True,
               "disposable_routing": {"approved_profile_selected": True, "changed_plan_kept_legacy": True,
                                      "rollback_preserved_history": True, "final_default": reverted["default"]},
               "scheduling": {"preview": observation[0], "dispatched": dispatched[0], "idempotent": True}}
    path = output / "receipt.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
