"""Export a private, read-only index of registered React destinations for Classic sites."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlencode

from lib.cti_dashboard_metadata import NAVIGATION_SCHEMA as SCHEMA, links_digest

from .classic_details import ClassicDetails, ClassicReruns, action_link
from .classic_failures import ClassicFailures, bucket_id
from .classic_files import ClassicFiles, File
from .classic_links import file_link, producer_urls
from .classic_promotion import ClassicPromotion
from .classic_refresh import ClassicRefresh
from .classic_schedules import ClassicSchedules, read_log, summary_rows
from .store import Store

ROOT = Path(__file__).resolve().parents[1]


def link_key(role, path, test=""):
    """Use the same UTF-8 tuple in Classic PHP and Perl. No host paths in the index."""
    return sha256(f"{role}\0{path}\0{test}".encode()).hexdigest()


def action_file_key(info, digest):
    """Catch alternate spellings of the same approved file on a shared filesystem."""
    return f"{info.st_dev}:{info.st_ino}:{digest}"


def action_links(name, files, details, promote):
    """Hand off only whole, single-case summaries selected by the operator."""
    if not details.reruns:
        return
    promotion = ClassicPromotion(details.reruns, None) if promote else None
    records = promotion.records() if promotion else None
    for (_, identifier), expected in details.reruns.attempts.items():
        record = details.captured_case(name, identifier)
        log, digest, test = record["log"], record["log_sha256"], record["test"]
        raw, _, info = files.read(name, File("log", log))
        rows = summary_rows(raw.decode("utf-8", errors="replace").splitlines(), require_complete=True)
        if (sha256(raw).hexdigest() != digest
                or [(line, kind) for line, kind in rows if kind] != [(test, record["type"])]):
            raise ValueError("Action cutover requires a current single-case summary matching the saved failure")
        detail = details.href(name, log, digest, test)
        rerun = details.reruns.view(name, identifier, details.paths[name], record)
        if not detail or not rerun or rerun.get("attempt") != expected:
            raise ValueError("Verify the linked native attempt, saved source and original master before cutover")
        if promotion:
            # Validate compared bytes without creating a Git review, writing
            # adoption state or granting this index access to site credentials.
            promotion.candidate(name, identifier, details.paths[name], record, records)
        for action in (("rerun", "remaster") if promotion else ("rerun",)):
            route = action_link(detail, action, expected)
            yield action, Path(log), route
            yield action + "-file", action_file_key(info, digest), route


def export(base, name, files, details, aliases=(), *, promote=False, git_enrollment=False, start=False):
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
    for role, path, route in action_links(name, files, details, promote):
        add(role, path, route)
    identity = schedule["schedule"]
    if git_enrollment:
        add("enroll", "git", "/test-adoption")
    if start:
        add("start", identity, "/classic-start?" + urlencode({"start": name}))
    add("matrix", identity, "/classic-schedule?" + urlencode({"schedule": name}))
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
        snapshot = files.failures.snapshot(name)
        report = "/classic-failures?" + urlencode({"schedule": name})
        add("report", identity, report)
        if files.failures.refresher and name in files.failures.refresher.names:
            # Only an explicitly migrated campaign hands writable links to the
            # dashboard. A Classic bookmark opens a review, never a mutation.
            editor = "/classic-known-failures?" + urlencode({"schedule": name})
            add("cutover", identity, report)
            add("ascii", identity, "/v1/classic-failures/" + name + "?ascii=1")
            add("bulk", identity, editor)
            add("import", identity, editor + "&mode=import")
            for row, bucket in zip(schedule["rows"], snapshot["buckets"]):
                scope = bucket["options"] + "\0" + bucket["view"]
                route = editor + "&bucket=" + bucket_id(schedule, row)
                add("edit", identity, route, scope)
                for day in bucket["days"]:
                    add("edit", identity, route + "&day=" + day, scope + "\0" + day + "\0" + bucket["cells"][day]["log"])
                    add("refresh", identity, report + "&refresh=" + day, day)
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
    return {"schema": SCHEMA, "links": links, "links_sha256": links_digest(links)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="browser-visible native dashboard URL")
    parser.add_argument("--git-enrollment", action="store_true", help="offer the configured Git Add tests form")
    parser.add_argument("--start-tests", action="store_true", help="offer the registered schedule in Start tests")
    parser.add_argument("--cutover-state", type=Path,
                        help="opt into native reports, refresh and annotation writes for this fully migrated site")
    parser.add_argument("--action-state", type=Path,
                        help="dashboard state directory for verifying reruns, defaults to --cutover-state")
    parser.add_argument("--classic-rerun", action="append", default=[], metavar="NAME=CASE_ID=ATTEMPT_ID",
                        help="move one single-case summary's rerun form to its verified native binding")
    parser.add_argument("--enable-classic-promotion", action="store_true",
                        help="also move the selected summaries' remaster forms to Git promotion review")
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
        failures.files = files
        if args.classic_rerun:
            state = args.action_state or args.cutover_state
            if not state or not (state / "head.json").is_file():
                raise ValueError("Use --action-state with the dashboard's results store for action cutover")
            details.reruns = ClassicReruns(args.classic_rerun, details.paths, Store(state.resolve(strict=True)))
        elif args.enable_classic_promotion or args.action_state:
            raise ValueError("Choose single-case summaries with --classic-rerun before moving actions")
        if args.cutover_state:
            state = args.cutover_state.resolve(strict=True)
            if not (state / "head.json").is_file() or not (state / "classic-annotations").is_dir():
                raise ValueError("Start the dashboard with the same state directory and --enable-classic-annotations")
            ClassicRefresh(failures, [name], state)
        print(json.dumps(export(args.base, name, files, details, args.alias, promote=args.enable_classic_promotion,
                                git_enrollment=args.git_enrollment, start=args.start_tests),
                         sort_keys=True, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
