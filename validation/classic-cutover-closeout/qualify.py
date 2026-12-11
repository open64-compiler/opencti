"""Requalify supported dashboard and replay workflows with isolated local fixtures."""

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
CHECKS = {
    "schedule_matrix": ("classic-schedule",),
    "failure_filters": ("classic-failures",),
    "logs_options_cache_and_failure_navigation": ("classic-native-navigation",),
    "known_failure_edit_and_import": ("classic-annotations",),
    "per_test_details": ("classic-details",),
    "reviewed_schedule_submission_and_grouping": ("classic-native-actions",),
    "linked_native_rerun": ("classic-native-rerun",),
    "git_enrollment_and_withdrawal": ("git-adoption-dashboard",),
    "mixed_baseline_batch_and_resume": ("classic-batch-promotion", "--with-filter"),
    "live_compile_run_compare_and_reconnect": ("run-progress", "--phases"),
    "hooks_auxiliary_build_filters_and_diagnostic_replay": ("regression-suite",),
    "profile_training_dwarf_replay_and_retirement_boundary": ("cutover-b11-b13", "--browser"),
}


def python_command(fixture, *args):
    return [sys.executable, "-B", str(ROOT / "validation" / fixture / "check.py"), *args]


def run(item):
    name, command = item
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(f"{name} failed\n{result.stdout}{result.stderr}")
    # The individual drivers verify the verdicts and invariants before
    # returning. Keep their private fixture paths out of this aggregate.
    return name, "passed"


def main():
    checks = {name: python_command(*fixture) for name, fixture in CHECKS.items()}
    checks["java_dtm_status_cancel_and_replay"] = [
        "docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid",
        "--mount", f"type=bind,source={ROOT},target=/src,readonly", "opencti:dtm-native-pilot", "--dashboard", "--two-slots",
    ]
    result = dict(run(item) for item in checks.items())
    print(json.dumps({"local_workflows": result, "B02": "separate_verification_computer"}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
