"""Exercise native P3-01 resolution against stock Test Manager on the same packet."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.native_catalog import read_stock_options
from cti.snapshots import Entry, pack
from cti.store import Store, sha256
from validation.phase2.check_p2_01 import inventory

FIXTURE = ROOT / "validation/phase0/adoption-fixtures"
UNIT = "Regression/Adoption"
SUITE = f"groups/{UNIT}"


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def fixtures():
    manifest = json.loads((FIXTURE / "manifest.json").read_bytes())["files"]
    original = {}
    for name, item in manifest.items():
        if name.startswith("groups/"):
            content = (FIXTURE / name).read_bytes()
            require(sha256(content) == item["sha256"], f"prepared input changed: {name}")
            original[name] = Entry(item["mode"], content)
    extra = {
        "groups/tmconfig": b"CHILDREN=Regression\n",
        "run.opt": b'export SELECTIONS=Regression\nexport OPT_LEVEL=1 CC_OPTIONS="-DOPT_PROFILE=7 -g"\n'
                   b'export CC=/opt/open64/bin/opencc CXX=/opt/open64/bin/openCC\n',
        "extra.opt": b"export OPT_LEVEL=2\n",
        SUITE + "/tmconfig.env": b'p*:CC_OPTIONS="-DPATTERN -g"\npair:OPT_LEVEL=3\n',
        SUITE + "/Src/pair.tmconfig": b"OPT_LEVEL=1\nTEST_AUXFILES=fixture.h\nRUN_STDIN_INPUT=stdin.data\n",
        SUITE + "/Src/fixture.h": b"#define P301_AUX 3\n",
        SUITE + "/Src/stdin.data": b"payload\n",
        SUITE + "/Src/native_case.c": b"int main(void) { return 0; }\n",
        SUITE + "/Src/native_case.C": b"int main() { return 1; }\n",
        SUITE + "/tmconfig.list": b"joined: named_primary.c named_helper.c\n",
        SUITE + "/Src/named_primary.c": b"int main(void) { return 0; }\n",
        SUITE + "/Src/named_helper.c": b"int named_helper(void) { return 0; }\n",
        SUITE + "/Masters/pair.out": b"",
        "groups/Regression/LocalOnly/Src/direct.c": b"int main(void) { return 0; }\n",
        "groups/Regression/LocalOnly/tmconfig": b"OPT_LEVEL=3\n",
    }
    return {**original, **{name: Entry(0o644, data) for name, data in extra.items()}}, original


def call(store, *args, expected=0, env=None):
    result = subprocess.run([sys.executable, "-B", "-m", "cti.native_catalog", "--state-dir", str(store.root), *args],
                            cwd=ROOT, env=env, capture_output=True, timeout=45)
    require(result.returncode == expected, f"{args[0]} returned {result.returncode}: {result.stderr.decode()}")
    return json.loads(result.stdout if expected == 0 else result.stderr)


def assert_parity(store, worker, packet, *, late=(), trusted=False):
    early = ("OPT_LEVEL=4",)
    observed = read_stock_options(worker, packet.read_bytes(), dict(item.split("=", 1) for item in early),
                                  dict(item.split("=", 1) for item in late), "oracle")["catalog"]
    argv = ["resolve", "--archive", str(packet), "--image", worker.image]
    argv += [arg for pair in (("--early", item) for item in early) for arg in pair]
    argv += [arg for pair in (("--set", item) for item in late) for arg in pair]
    argv.append("--trusted-legacy-options" if trusted else "--stock-defaults")
    native = call(store, *argv)
    tests = {item["id"]: item for item in native["tests"]}
    require(tests.keys() == observed.keys(), f"stock and native test IDs differ: {list(observed)} != {list(tests)}")
    for identifier, item in tests.items():
        source_names = [Path(source["path"]).name for source in item["sources"]]
        require(source_names == observed[identifier]["sources"], f"source component list differs for {identifier}")
        effective = {key: option["value"] for key, option in item["options"].items()}
        stock = observed[identifier]["options"]
        differences = {key: [effective.get(key), stock.get(key)] for key in effective.keys() | stock.keys()
                       if effective.get(key) != stock.get(key)}
        require(not differences, f"effective options differ for {identifier}: {differences}")
    return native


def validate(store, worker, output):
    entries, prepared = fixtures()
    archive = output / "captured-inputs.tar"
    archive.write_bytes(pack(entries))
    overlays = ("OPT_LEVEL=0", "Regression_Adoption_rejected_OPT_LEVEL=1")
    parent = assert_parity(store, worker, archive, late=overlays)
    direct = assert_parity(store, worker, archive, late=(*overlays, f"SELECTIONS={UNIT}/"))
    root = assert_parity(store, worker, archive, late=(*overlays, "SELECTIONS=.all."))
    unenrolled = assert_parity(store, worker, archive, late=("SELECTIONS=Regression/LocalOnly",))
    filtered = assert_parity(store, worker, archive, late=("TESTS=pair.list skipped.c one.c",))

    tests = {test["name"]: test for test in parent["tests"]}
    expected = {"pair.list", "joined", "rejected.c", "native_case.c", "native_case.C"}
    for plan in (parent, direct, root):
        require({test["name"] for test in plan["tests"]} == expected, "parent or direct discovery missed an expected ID")
    require(len(filtered["tests"]) == 1 and filtered["tests"][0]["name"] == "pair.list",
            "inclusion overrode a skip or selected a multi-source component")
    require([test["id"] for test in unenrolled["tests"]] == ["Regression/LocalOnly/direct.c"],
            "direct selection incorrectly required parent enrollment")
    require(unenrolled["tests"][0]["options"]["OPT_LEVEL"] == {
        "value": "3", "origin": "groups/Regression/LocalOnly/tmconfig:1",
    }, "unit option did not override the run option layers")
    require([Path(file["path"]).name for file in tests["pair.list"]["auxiliary"]] == ["fixture.h", "stdin.data"],
            "the auxiliary file or stdin input was missed")
    require(tests["native_case.c"]["sources"][0]["frontend"] == "CC"
            and tests["native_case.C"]["sources"][0]["frontend"] == "CXX", "case-sensitive extension mapping drifted")
    require(tests["rejected.c"]["options"]["CT_NEG"]["value"] == "true", "per-test negative compile setting was lost")
    require(tests["rejected.c"]["options"]["OPT_LEVEL"]["origin"] == "-x #2", "scoped command-line override lost origin")
    require(tests["pair.list"]["options"]["CC_OPTIONS"]["origin"].endswith("tmconfig.env:1")
            and tests["pair.list"]["options"]["OPT_LEVEL"]["origin"].endswith("pair.tmconfig:1"),
            "pattern and per-test option origins were lost")
    require(filtered["tests"][0]["options"]["OPT_LEVEL"]["value"] == "1", "test override did not beat extra.opt")
    require(assert_parity(store, worker, archive, late=overlays)["id"] == parent["id"], "identical resolution changed the plan ID")

    dynamic = output / "legacy-options.tar"
    entries["run.opt"] = Entry(0o644, b"export SELECTIONS=Regression/Adoption\nexport CC_OPTIONS=\"-D$(printf FEATURE)=1\"\n")
    dynamic.write_bytes(pack(entries))
    before = store.records()
    rejected = call(store, "resolve", "--archive", str(dynamic), "--image", worker.image, expected=2)
    require(rejected["error"]["code"] == "legacy_options_required" and store.records() == before,
            "dynamic options ran without explicit owner intent")
    legacy = assert_parity(store, worker, dynamic, late=("TESTS=rejected.c",), trusted=True)
    require(legacy["tests"][0]["options"]["CC_OPTIONS"] == {"value": "-DFEATURE=1", "origin": "stock run.opt"},
            "explicit trusted stock evaluation lost value or origin")
    rejected_archive = output / "preprocessed.tar"
    entries["run.opt"] = Entry(0o644, b"export SELECTIONS=Regression/Adoption\n")
    entries[SUITE + "/tmconfig"] = Entry(0o644, b"%if 1\nUNIT_DRIVER=regression.pl\n%endif\n")
    rejected_archive.write_bytes(pack(entries))
    before = store.records()
    rejection = call(store, "resolve", "--archive", str(rejected_archive), "--image", worker.image, expected=2)
    require(rejection["error"]["code"] == "unsupported_tmconfig" and store.records() == before,
            "unsupported tmconfig should block without committing a plan")

    checkpoint = store.checkpoint()
    initial = call(store, "prepare", parent["id"], "--run-key", "initial")
    before_retry = store.records()
    require(call(store, "prepare", parent["id"], "--run-key", "initial") == initial and store.records() == before_retry,
            "retry wrote a second attempt")
    archive.rename(output / "relocated-inputs.tar")
    disconnected = {**os.environ, "DOCKER_CONTEXT": "", "DOCKER_HOST": f"unix://{output}/missing.sock"}
    require(call(store, "show", parent["id"], env=disconnected) == parent, "offline plan could not be read")
    rerun = call(store, "prepare", parent["id"], "--run-key", "rerun", "--rerun-of", "initial", env=disconnected)
    require(rerun["rerun_of"] == initial["run_id"] and rerun["run_id"] != initial["run_id"], "rerun reused the original run")
    original_ids = {attempt["id"] for attempt in initial["attempts"]}
    require(not original_ids.intersection(attempt["id"] for attempt in rerun["attempts"]), "rerun reused an attempt ID")
    attempts = [row for row in store.records() if row["kind"] == "attempt"]
    for row in attempts:
        require(row["data"]["resolved_options"] == next(test["options"] for test in parent["tests"] if test["id"] == row["key"][2]),
                "rerun resolved options from current input instead of the pinned plan")
    copy = store.export(output / "restored-state")
    copy.recover()
    require(copy.records() == store.records() and call(copy, "show", parent["id"], env=disconnected) == parent,
            "backup and committed tail lost saved options or attempt identities")
    for name, entry in prepared.items():
        require((FIXTURE / name).read_bytes() == entry.data, f"legacy fixture changed: {name}")
    return {"plan_id": parent["id"], "test_ids": [test["id"] for test in parent["tests"]],
            "stock_parity": ["parent", "direct", "all", "unenrolled_direct", "includes_and_skips", "trusted_legacy_options"],
            "option_origin_examples": {"pair_compile": tests["pair.list"]["options"]["CC_OPTIONS"],
                                       "negative_compile": tests["rejected.c"]["options"]["CT_NEG"]},
            "unsupported": [rejected["error"]["code"], rejection["error"]["code"]],
            "checkpoint": checkpoint, "initial": initial, "rerun": rerun, "offline_restore_verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("Keep validation state outside the checkout")
    output.mkdir(mode=0o700)
    worker = DockerWorker(args.image)
    worker.preflight("p301-validation")
    before = inventory()
    result = validate(Store.create(output / "state"), worker, output)
    require(inventory() == before, "catalog resolution changed Docker inventory")
    result["docker_inventory_restored"] = True
    (output / "receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "receipt.json")


if __name__ == "__main__":
    main()
