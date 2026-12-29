#!/usr/bin/env python3
"""Plan, run or stage a Docker regression campaign using Python."""

import argparse
from http.client import HTTPConnection
import json
import os
import time
from uuid import uuid4
from pathlib import Path
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cti.config import load_config
from cti.native_catalog import NATIVE_OPTIONS, prepare, resolve_plan, retained_plan
from cti.native_harness import execute
from cti.snapshots import read_regular
from cti.store import Store


def pool_run(args, plan):
    token = os.environ.get("OPENCTI_DTM_TOKEN")
    if not token or not args.dtm_port or not 1 <= args.dtm_port <= 65535:
        raise ValueError("Set OPENCTI_DTM_TOKEN and supply --dtm-port")
    key = args.run_key or uuid4().hex

    def request(method, path, data=None):
        connection = HTTPConnection("127.0.0.1", args.dtm_port, timeout=60)
        try:
            connection.request(method, "/v1/dtm/jobs" + path, json.dumps(data) if data else None,
                               {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = connection.getresponse()
            result = json.load(response)
            if response.status != 200:
                raise ValueError(result["error"]["message"])
            return result["data"]
        finally:
            connection.close()

    print("dTM run key " + key, file=sys.stderr, flush=True)
    payload = {"run_key": key, "plan": plan["id"]}
    if args.pool is not None:
        payload["pool"] = args.pool
    if args.retry_lost:
        payload["retry_lost"] = True
    if args.resume_unstarted:
        payload["resume_unstarted"] = True
    if args.priority is not None:
        payload["priority"] = args.priority
    job = request("POST", "", payload)
    path = "/" + key
    if args.retry_lost:
        path += "/campaign"
        job = request("GET", path)
    while job["state"] in {"queued", "running", "cancelling", "retrying"}:
        time.sleep(.5)
        job = request("GET", path)
    return job


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if any(item == "-d" or item == "-nod" or item.startswith("-d=") for item in argv):
        from cti.tm_classic import classic_main
        return classic_main(argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path, help="initialized OpenCTI dashboard state directory")
    parser.add_argument("--config", type=Path, help="OpenCTI configuration file for new plans")
    actions = parser.add_subparsers(dest="action", required=True)
    plan_cmd = actions.add_parser("plan", help="pin a packet and show its selected tests")
    plan_cmd.add_argument("--archive", type=Path, required=True)
    plan_cmd.add_argument("--reviewed-collector-sha256", metavar="ARCHIVE_SHA256",
                          help="allow trusted script discovery as this Linux user for this exact archive")
    stage = actions.add_parser("stage-dtm", help="stage a pinned native plan for Java dTM unit dispatch")
    stage.add_argument("--plan", required=True, help="full pinned plan ID")
    stage.add_argument("--group", required=True, help="positive Java dTM group ID")
    stage.add_argument("--work-dir", required=True, type=Path, help="new absolute campaign directory")
    run_cmd = actions.add_parser("run", help="run a packet or a saved plan and publish its results")
    run_cmd.add_argument("--provider", choices=["local", "java-dtm"], default="local")
    run_cmd.add_argument("--retry-lost", action="store_true",
                         help="retry confirmed CPU worker loss up to twice and report combined results")
    run_cmd.add_argument("--resume-unstarted", action="store_true",
                         help="restore verified queued CPU units after a managed controller restart")
    run_cmd.add_argument("--priority", type=int, help="managed priority within the user policy")
    run_cmd.add_argument("--pool", help="managed primary pool or primary/fallback")
    run_cmd.add_argument("--dtm-port", type=int, help="local dashboard port")
    source = run_cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--plan", help="full plan ID reported by plan")
    run_cmd.add_argument("--run-key", help="reuse the same key with the same plan to resume an interrupted invocation")
    for command in (plan_cmd, run_cmd):
        target = command.add_mutually_exclusive_group(required=command is plan_cmd)
        target.add_argument("--image", help="local Docker image ID")
        target.add_argument("--linux-toolchain", help="direct Linux dTM worker probe fingerprint")
        command.add_argument("--wrapper-platform", choices=["linux/amd64", "linux/arm64"],
                             help="pin application.py and script-driver.py units for managed dTM")
        command.add_argument("-px", "--early", action="append", default=[], metavar="NAME=VALUE",
                             help="override defaults before loading packet options")
        command.add_argument("-x", "--set", action="append", default=[], metavar="NAME=VALUE",
                             help="override packet options after loading them")
    args = parser.parse_args(argv)
    if args.action == "run" and args.retry_lost and args.provider != "java-dtm":
        parser.error("--retry-lost requires --provider java-dtm")
    if args.action == "run" and args.resume_unstarted and args.provider != "java-dtm":
        parser.error("--resume-unstarted requires --provider java-dtm")
    if args.action != "stage-dtm" and args.archive and not (args.image or args.linux_toolchain):
        run_cmd.error("--archive requires --image or --linux-toolchain")
    if args.action != "stage-dtm" and not args.archive and (args.image or args.linux_toolchain or args.early or args.set):
        run_cmd.error("--image, --linux-toolchain, --early and --set require --archive")

    if args.action != "stage-dtm" and args.wrapper_platform and (
            not args.archive or (args.action == "run" and args.provider != "java-dtm")):
        parser.error("--wrapper-platform needs --archive with --image or --linux-toolchain and runs with --provider java-dtm")

    try:
        store = Store(args.state_dir)
        if args.action == "stage-dtm":
            from cti.dtm_worker import stage_group
            print(json.dumps(stage_group(store, args.plan, args.group, args.work_dir), indent=2))
            return 0
        if args.archive:
            _, policy = load_config(args.config)
            plan = resolve_plan(store, read_regular(args.archive), args.image, args.early, args.set,
                                native_only=True, regression_only=not args.wrapper_platform,
                                wrapper_platform=args.wrapper_platform, resource_policy=policy,
                                linux_toolchain=args.linux_toolchain,
                                reviewed_collector_sha256=getattr(args, "reviewed_collector_sha256", None))
        elif args.action == "run" and args.provider == "java-dtm":
            # The managed controller validates pinned CPU and approved GPU plans.
            plan = {"id": args.plan}
        else:
            plan = retained_plan(store, args.plan)
            if (plan.get("options_reader") != NATIVE_OPTIONS
                    or any(test.get("driver", "regression") != "regression" for test in plan["tests"])):
                raise ValueError("TM.py requires a local regression plan with literal native options")
        if args.action == "plan":
            result = {"plan_id": plan["id"], "image_id": plan["image_id"], "platform": plan["platform"],
                      "tests": [test["id"] for test in plan["tests"]]}
            if "linux_toolchain" in plan:
                result["linux_toolchain"] = plan["linux_toolchain"]
            status = 0
        else:
            if args.provider == "java-dtm":
                result = pool_run(args, plan)
            else:
                if "linux_toolchain" in plan:
                    raise ValueError("Direct Linux plans require --provider java-dtm")
                if args.pool or args.dtm_port or args.priority is not None:
                    raise ValueError("--pool, --priority and --dtm-port require --provider java-dtm")
                prepared = prepare(store, plan["id"], args.run_key)
                result = {"plan_id": plan["id"], **execute(store, prepared["run_key"])}
                result["dashboard_path"] = "/?run=" + result["run_id"]
            if result["state"] != "completed":
                status = 2
            else:
                status = int(result["totals"][2] > 0)
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "tm_unavailable"), "message": str(exc)}}),
              file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
