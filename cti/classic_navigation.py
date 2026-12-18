"""Export a private, read-only index of registered React destinations for Classic sites."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from .classic_details import ClassicDetails
from .classic_failures import ClassicFailures, read_snapshot
from .classic_files import ClassicFiles, File
from .classic_links import file_link, producer_urls
from .classic_schedules import ClassicSchedules, read_log

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "opencti.classic-navigation/v1"


def link_key(role, path, test=""):
    """Use the same UTF-8 tuple in Classic PHP and Perl. No host paths in the index."""
    return sha256(f"{role}\0{path}\0{test}".encode()).hexdigest()


def export(base, name, files, details, aliases=()):
    # Apply the summary producer's origin and schedule validation.
    producer_urls(base, name, "log", "check")
    base = base.rstrip("/")
    schedule = files.schedules[name]
    links = {}
    blocked = set()

    def add(role, path, route, test=""):
        if not route:
            return
        key = link_key(role, path, test)
        url = base + route
        if key in links and links[key] != url:
            blocked.add(key)
        links[key] = url

    for section in ("results", "options"):
        add("registry", section, "/registries#" + section)
    for item in files.registered(name):
        if item.role in ("daily-cache", "known-cache"):
            continue  # Cache locations must match the original schedule, even for shared weekdays.
        path = schedule["schedule"] if item.role == "schedule" else item.path
        add(item.role, path, files.href(name, item.role, item.path))

    # An operator can map an external dTM filename to a staged --classic-file.
    for alias in aliases:
        original, sep, filename = alias.partition("=")
        item = files.extra[name].get(filename)
        if not sep or not Path(original).is_absolute() or not item:
            raise ValueError("Use --alias /original/path=registered-filename")
        add("file", original, file_link(name, item.key))

    if name in files.failures.paths:
        snapshot = read_snapshot(files.failures.paths[name], schedule)
        for item in files.registered(name):
            if item.role in ("daily-cache", "known-cache"):
                path = Path(snapshot["cache_dir"]) / f"errors.{item.path or 'known_failures'}.cache"
                add(item.role, path, files.href(name, item.role, item.path))
        for bucket in snapshot["buckets"]:
            for cell in bucket["cells"].values():
                log, digest = cell["log"], cell["sha256"]
                if not digest:
                    continue
                for path in cell["reruns"]:
                    rerun = File("rerun", path, log, digest)
                    add("log", path, files.href(name, "rerun", path, log, digest))
                    for companion in rerun.companions():
                        add(companion.role, companion.path,
                            files.href(name, companion.role, companion.path, log, digest))
                if name not in details.paths or not cell["failures"]:
                    continue
                live = read_log(log, identify=True)
                if live.digest != digest:
                    continue
                for failure in cell["failures"]:
                    test = failure["test"]
                    if (live.failures or {}).get(test) != failure["type"]:
                        continue
                    href = details.href(name, log, digest, test)
                    if href:
                        add("case", log, href + "&live=1", test)

    if blocked:
        raise ValueError("Conflicting native links. Choose a single parent for each registration.")
    return {"schema": SCHEMA, "links": links}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="browser-visible native dashboard URL")
    parser.add_argument("--classic-schedule", required=True, metavar="NAME=PATH")
    for option in ("classic-failures", "classic-details", "classic-file", "classic-artifact-root", "alias"):
        parser.add_argument("--" + option, action="append", default=[])
    args = parser.parse_args()
    try:
        schedules = ClassicSchedules([args.classic_schedule], ROOT, None)
        name, = schedules.schedules
        failures = ClassicFailures(args.classic_failures, None, schedules, ROOT)
        details = ClassicDetails(args.classic_details, failures, ROOT)
        if not args.classic_artifact_root:
            raise ValueError("Use the same --classic-artifact-root settings as the dashboard")
        files = ClassicFiles(args.classic_artifact_root, schedules, failures, extra_files=args.classic_file)
        print(json.dumps(export(args.base, name, files, details, args.alias), sort_keys=True, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
