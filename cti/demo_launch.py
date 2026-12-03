"""Sample submission plans and outcomes for the laptop demo."""

from datetime import datetime, timezone

from .ingest import Batch
from .store import sha256

CAMPAIGN = "demo-web-submissions"
MACHINE = {"id": "demo", "label": "Demo laptop", "platform": "Simulated results"}
COMPILERS = {"demo-baseline": "Demo baseline", "demo-candidate": "Demo candidate"}
AI_UNIT = "Demo/AI Optimization"
SOFTMAX = f"{AI_UNIT}/softmax_strict"
TESTS = {
    f"{AI_UNIT}/gemm": AI_UNIT,
    f"{AI_UNIT}/mla": AI_UNIT,
    SOFTMAX: AI_UNIT,
    "Demo/Compiler Regression/loop_lowering": "Demo/Compiler Regression",
}
SAMPLE_GROUP = {
    "request_id": sha256(b"opencti-demo-ai-optimization")[:32],
    "name": "AI Optimization",
    "tests": sorted(test for test, unit in TESTS.items() if unit == AI_UNIT),
}


def start(store, job):
    batch = Batch()
    batch.add("campaign", [CAMPAIGN], {"label": "Demo submissions", "group": "demo"})
    batch.add("run", [CAMPAIGN, job["run_key"]], {
        "label": job["compiler"], "state": "running", "totals": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "compiler": job["compiler"], "options": {"Mode": "Simulated"},
        "target_machine": MACHINE["label"], "target_id": MACHINE["id"],
        "test_groups": sorted({TESTS[test] for test in job["tests"]}),
    })
    store.commit("demo-start:" + job["run_key"], batch.records)


def complete(store, job):
    run_key = [CAMPAIGN, job["run_key"]]
    run = next(record for record in store.records() if record["kind"] == "run" and record["key"] == run_key)
    batch = Batch()
    failed = 0
    for test in job["tests"]:
        sample_regression = job["candidate"] and test == SOFTMAX
        failed += sample_regression
        status, tag = ("failed", "DiffPgmOut") if sample_regression else ("passed", "SuccessExec")
        key = [*run_key, test, "original"]
        batch.add("test", [CAMPAIGN, test], {"label": test})
        batch.add("attempt", key, {
            "label": test, "status": status, "category": status, "raw_tag": tag,
            "preservation": "Demo artifacts", "launch_comparison": test,
        })
        outcome = "Example output differs from the expected output." if sample_regression else "Example output matches."
        batch.artifact(key, {"stdout.log": f"OpenCTI simulated test\n{test}\n{outcome}\n".encode()})
    batch.records.append({
        **run, "version": run["version"] + 1,
        "data": {**run["data"], "state": "completed", "totals": [len(job["tests"]), len(job["tests"]) - failed, failed]},
    })
    store.commit("demo-complete:" + job["run_key"], batch.records, batch.objects)
