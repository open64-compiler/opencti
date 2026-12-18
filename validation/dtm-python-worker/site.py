"""Operator-run preflight and acceptance for two independently provisioned Docker engines."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if os.getenv('DTM_TEST_RUNTIME'):
    sys.exit('Unset DTM_TEST_RUNTIME to qualify this checkout')

from managed import check
from cti.dtm_hosts import Engine, Hosts
from cti.worker_profiles import PLATFORMS
from cti.backends.docker import DockerWorker


def preflight(config, scheduler, worker):
    if not isinstance(config, dict) or set(config) != {"ssh_hosts", "local_hosts", "platform"}:
        raise ValueError("Use a separate targets file with ssh_hosts, local_hosts and platform")
    platform = config["platform"]
    if platform not in PLATFORMS or not config["ssh_hosts"]:
        raise ValueError("Require a supported Linux platform and at least one SSH worker")
    inventory = {"a": 1, "b": 1}
    hosts = Hosts(Engine(worker, platform=platform), config)
    DockerWorker(scheduler, platform=platform).verify_runtime()
    Engine(worker, platform=platform).sample()  # Controller also resolves and replays this image.
    hosts.probe({"profiles": inventory, "machines": inventory})
    for host in inventory:
        if hosts.blocked(host):
            raise ValueError(f"Worker {host} unavailable ({hosts.blocked(host)}). Check SSH, engine ID, image and load")
    if len({s["engine"] for s in hosts.samples.values()}) != 2:
        raise ValueError("Two distinct Docker engine IDs are required")
    return {h: {k: v for k, v in s.items() if k != "engine"} for h, s in hosts.samples.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", required=True, type=Path)
    parser.add_argument("--scheduler", required=True, help="full local managed scheduler image ID")
    parser.add_argument("--worker", required=True, help="full GCC worker image ID installed on every engine")
    parser.add_argument("--execute", action="store_true", help="launch temporary jobs after preflight")
    parser.add_argument("--report", type=Path, help="new JSON report path for --execute")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use normal Python with assertions enabled")
    if args.report and (not args.execute or args.report.exists()):
        parser.error("Use a new report path together with --execute")
    config = json.loads(args.targets.read_bytes())
    samples = preflight(config, args.scheduler, args.worker)
    print(json.dumps(samples, indent=2), flush=True)
    if args.execute:
        for key in ("DTM_TEST_FAULTS", "DTM_TEST_PACKAGE", "DTM_TEST_BROWSER", "DTM_TEST_REPORT"):
            os.environ.pop(key, None)
        if args.report:
            os.environ["DTM_TEST_REPORT"] = str(args.report)
        with TemporaryDirectory(prefix="dtm-qualification-") as directory:
            check(Path(directory).resolve(), args.scheduler, args.worker, deployment=config)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
