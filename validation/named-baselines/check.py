"""Verify named comparisons and protected pruning with real local ARM64 compile runs."""

import argparse
from datetime import date, timedelta
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.compiler_baselines import ADMIN_ROOT, approval_records, bind, report
from cti.ingest import row
from cti.native_catalog import resolve_plan, retained_plan
from cti.records import identity
from cti.serve import make_server
from cti.snapshots import archive_entries, Entry, pack
from cti.store import Store

FIXTURE = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))
TESTS = sorted(FIXTURE["TESTS"])
REVISION = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def build(root, base, images, failure=None):
    tag = "opencti-baseline-check:" + uuid4().hex
    (root / "gcc-fixture").write_text(
        '#!/bin/sh\nfor operand do\n  case "${operand##*/}" in\n'
        f"    {failure or 'no-matching-test'}.c) echo 'isolated compiler fixture rejection' >&2; exit 1;;\n"
        '  esac\ndone\nexec /usr/bin/gcc-upstream "$@"\n'
    )
    (root / "Dockerfile").write_text(
        f"FROM {base}\nRUN mv /usr/bin/gcc /usr/bin/gcc-upstream\nCOPY gcc-fixture /usr/bin/gcc\n"
        f"RUN chmod 755 /usr/bin/gcc\nLABEL org.opencti.validation={tag}\n"
    )
    subprocess.run(["docker", "build", "--quiet", "--pull=false", "--network", "none", "--platform", "linux/arm64",
                    "-t", tag, str(root)], check=True, stdout=subprocess.DEVNULL)
    images.append(tag)
    image, platform = FIXTURE["inspect"](tag)
    assert platform == "linux/arm64"
    return image


def request(server, path, *, body=None, credentials=None, expected=200):
    connection = HTTPConnection(*server.server_address, timeout=30)
    headers = credentials or {}
    try:
        connection.request("GET" if body is None else "POST", path,
                           None if body is None else json.dumps(body),
                           {**headers, "Content-Type": "application/json"} if body is not None else headers)
        response = connection.getresponse()
        raw = response.read()
        assert response.status == expected, (path, expected, response.status, raw)
        if response.headers.get_content_type() == "application/json":
            value = json.loads(raw)
            return value["data" if expected == 200 else "error"]
        return raw.decode()
    finally:
        connection.close()


def verify(root, base, images):
    state = Store.create(root / "state")
    scope = root / "build"
    scope.mkdir()
    release, stable, experiment = [build(scope, base, images, failure)
                                   for failure in (None, "bug16160", "bug15841")]
    entries = archive_entries(pack(FIXTURE["packet"](REVISION)), allow_links=True)
    options = entries["run.opt"]
    entries["run.opt"] = Entry(options.mode, options.data +
                               b"\nexport LINK_TESTS=false\nexport RUN_TESTS=false\nexport OUTPUT_COMPARE=false\n")
    for test in TESTS:
        path = "groups/" + test.rsplit("/", 1)[0] + "/Src/" + Path(test).stem + ".tmconfig"
        case_options = entries[path]
        entries[path] = Entry(case_options.mode, case_options.data.replace(b"RUN_TESTS=true", b"RUN_TESTS=false"))
    archive = pack(entries)
    for image in (release, stable, experiment):
        resolve_plan(state, archive, image, native_only=True)
    grants = {}
    for role in ("maintainer", "administrator"):
        path = root / (role + ".json")
        token = secrets.token_urlsafe(32)
        path.touch(mode=0o600)
        path.write_text(json.dumps({"actor": role, "token": token}))
        grants[role] = path, {"Authorization": "Bearer " + token}
    server = make_server(0, state.root, enable_launcher=True,
                         baseline_maintainer_credentials=grants["maintainer"][0],
                         baseline_admin_credentials=grants["administrator"][0])
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
    thread.start()
    policy = server.intent_policy
    browser = {"Authorization": "Bearer " + policy.browser_token, "X-CTI-Intent": policy.browser_intent,
               "Origin": policy.origin}
    client = {"Authorization": "Bearer " + policy.client_token}
    maintainer = grants["maintainer"][1]
    admin = grants["administrator"][1]

    def submit(compiler, names=()):
        payload = {"machine": "local", "compiler": compiler, "tests": TESTS, "request_id": uuid4().hex}
        if names:
            payload["comparison_baselines"] = list(names)
        receipt = request(server, "/v1/execution-providers/local-docker/jobs", credentials=browser, body=payload)
        return payload, receipt["children"][0]["run_id"]

    def wait(identifier):
        deadline = monotonic() + 90
        while monotonic() < deadline:
            run = next((record["data"] for record in reversed(state.records())
                        if record["kind"] == "run" and identity("run", record["key"]) == identifier), None)
            if run and run["state"] not in {"planned", "running"}:
                assert run["state"] == "completed", run
                return run["totals"]
            sleep(.2)
        raise AssertionError("Timed out waiting for the local compile-only run")

    def operation(name, payload, credentials=maintainer, expected=200):
        return request(server, ADMIN_ROOT + "/" + name, credentials=credentials, body=payload, expected=expected)

    def approve(alias, version, run):
        return operation("approve", {"alias": alias, "version": version, "runs": [run]})["snapshot"]

    version_a, version_b, version_c = ("fixture_2026_12_16_10_00", "fixture_2026_12_16_11_00",
                                     "fixture_2026_12_16_12_00")
    try:
        for version, image in zip((version_a, version_b, version_c), (release, stable, experiment)):
            body = {"version": version, "image": image, "revision": REVISION}
            operation("register", body, browser, 403)
            operation("register", body)
        operation("register", {"version": version_a, "image": experiment, "revision": REVISION}, expected=409)
        _, ref_a = submit(release)
        assert wait(ref_a) == [2, 2, 0]
        _, ref_b = submit(stable)
        assert wait(ref_b) == [2, 1, 1]
        snap_a = approve("release_baseline", version_a, ref_a)
        snap_b = approve("latest_stable", version_b, ref_b)

        requested = {"machine": "local", "compiler": experiment, "tests": TESTS,
                     "comparison_baselines": ["release_baseline", "latest_stable"]}
        coverage = request(server, "/v1/test-launch/baseline-preview", credentials=browser, body=requested)
        refs = coverage["jobs"][0]["references"]
        assert {key: item["snapshot"] for key, item in refs.items()} == {
            "release_baseline": snap_a, "latest_stable": snap_b}
        assert all(set(item["cases"].values()) == {"matched"} for item in refs.values())
        if os.environ.get("CTI_PLAYWRIGHT_MODULE"):
            output = subprocess.check_output(["node", str(Path(__file__).with_name("browser.cjs")),
                                              f"http://127.0.0.1:{server.server_address[1]}", experiment, *TESTS],
                                             text=True, timeout=60)
            selected = json.loads(output)
            candidate_request, candidate = selected["request"], selected["run"]
        else:
            candidate_request, candidate = submit(experiment, requested["comparison_baselines"])
        assert wait(candidate) == [2, 1, 1]
        comparisons = report(state.records(), candidate)["comparisons"]
        assert comparisons["release_baseline"]["counts"] == {"regression": 1, "passing": 1}, comparisons
        assert comparisons["latest_stable"]["counts"] == {"regression": 1, "fixed": 1}, comparisons
        html = request(server, "/baseline-comparison?run=" + candidate)
        assert "release_baseline" in html and "latest_stable" in html and "#attempt-" in html
        assert "Baseline comparisons" in request(server, "/run-matrix?view=times")
        detail = request(server, "/v1/runs/" + candidate)
        assert detail["baseline_comparison"].endswith(candidate), detail

        records = state.records()
        run = next(item["data"] for item in reversed(records) if item["kind"] == "run"
                   and identity("run", item["key"]) == candidate)
        candidate_plan = retained_plan(state, run["native_plan_id"], records)
        changed = candidate_plan["tests"][0]
        changed["options"]["OPT_LEVEL"] = {"value": "0", "origin": "validation"}
        coverage = bind(candidate_plan, archive, ["release_baseline"], approval_records(records))
        assert coverage["release_baseline"]["cases"][changed["id"]] == "incompatible"
        approve("latest_stable", version_c, candidate)
        retry = request(server, "/v1/execution-providers/local-docker/jobs", credentials=browser,
                        body=candidate_request)
        assert retry["children"][0]["run_id"] == candidate
        assert report(state.records(), candidate)["comparisons"] == comparisons
        operation("retire", {"snapshot": snap_b, "reason": "superseded reference"}, admin)
        active = {"snapshot": snap_a, "reason": "still selected"}
        assert operation("retire", active, admin, 409)["code"] == "baseline_active_alias"
        prune_b = {"snapshot": snap_b, "reason": "still used by retained comparison"}
        assert operation("prune/preview", prune_b, admin, 409)["code"] == "baseline_in_use"

        _, spare = submit(release)
        assert wait(spare) == [2, 2, 0]
        old = approve("latest_stable", version_a, spare)
        approve("latest_stable", version_c, candidate)
        prune = {"snapshot": old, "reason": "unused validation reference"}
        operation("retire", prune, admin)
        ordinary = request(server, "/v1/admin/retention/preview", credentials=browser,
                           body={"before": (date.today() + timedelta(days=1)).isoformat()})
        assert ordinary["runs"] == 0, ordinary
        for token in (browser, client, maintainer):
            operation("prune/preview", prune, token, 403)
        preview = operation("prune/preview", prune, admin)
        assert preview["runs"] == 1, preview
        state.commit("named-baselines-validation-update", [row("annotation", ["named-baselines-validation"], {})])
        stale = {**prune, "preview_id": preview["preview_id"]}
        assert operation("prune/apply", stale, admin, 409)["code"] == "retention_changed"
        preview = operation("prune/preview", prune, admin)
        apply = {**prune, "preview_id": preview["preview_id"]}
        operation("prune/apply", apply, browser, 403)
        assert operation("prune/apply", apply, admin) == preview
        assert operation("prune/apply", apply, admin) == preview
        state.recover()
        complete = state.records()
        assert old not in approval_records(complete)[0]
        assert {identity("run", record["key"]) for record in complete if record["kind"] == "run"} == {ref_a, ref_b, candidate}
        assert report(complete, candidate)["comparisons"] == comparisons
        print(json.dumps({"platform": "linux/arm64", "mode": "compile only",
                          "comparisons": {alias: item["counts"] for alias, item in comparisons.items()},
                          "alias_move_preserved_comparison": True, "admin_pruned_only_unused_reference": True},
                         indent=2))
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="opencti:b06-regression", help="existing local ARM64 GCC image")
    args = parser.parse_args()
    _, platform = FIXTURE["inspect"](args.base)
    assert platform == "linux/arm64"
    images = []
    try:
        with TemporaryDirectory(prefix="opencti-baselines-") as directory:
            verify(Path(directory), args.base, images)
    finally:
        if images:
            subprocess.run(["docker", "image", "rm", *images], check=True, capture_output=True)


if __name__ == "__main__":
    main()
