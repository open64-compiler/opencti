"""Classic file-backed operations using the dashboard's annotation rules."""
import argparse
from pathlib import Path
import socket
import sys
import time

from cti.classic_annotations import Context, mapped_import, records
from lib.classic_data import DAYS, classic_environment, read_cache, read_schedule, schedule_payload
from lib.classic_exports import cache_directory, failure_snapshot, locked_cache, publish_cache
from lib.cti_dashboard_metadata import week
from lib.cti_artifact_cgi import roots_from_env


class Campaign:
    def __init__(self, path, environment):
        if not path.is_absolute() or not path.is_file():
            raise ValueError("Specify an absolute schedule file.")
        if environment.get("REQUEST_METHOD"):
            roots = roots_from_env() or [Path(environment["CTI_HOME"])]
            if not any(path.resolve().is_relative_to(root.resolve()) for root in roots):
                raise PermissionError("Schedule outside the configured Classic site roots.")
        self.path = path
        self.environment = environment
        self.schedule = read_schedule(path, environment)
        self.data = schedule_payload(self.schedule, path, environment)
        directory = cache_directory(self.schedule, path, environment)
        if not directory.is_absolute():
            raise ValueError("The schedule must specify an absolute cache directory.")
        self.cache = directory / "errors.known_failures.cache"

    def context(self, scope, *, bulk):
        day = scope.get("day") or None
        previous = scope.get("prev_day") or day
        index = None
        if bulk:
            if not day or Path(scope["file"]) != self.cache:
                raise ValueError("Specify the schedule's known-failure cache and reference day.")
        else:
            if Path(scope["cache_dir"]) != self.cache.parent:
                raise ValueError("The cache directory does not match the schedule.")
            for i, row in enumerate(self.data["rows"]):
                if (row["options"], row["view"]) != (scope["opt"], scope.get("view", "")):
                    continue
                if day and row["logs"][day] != scope.get("log"):
                    continue
                if previous and scope.get("prev_log") and row["logs"][previous] != scope["prev_log"]:
                    continue
                index = i
                break
            if index is None:
                raise ValueError("The selected options, view or log do not match this schedule.")
        days = {day, previous} - {None}
        snapshot = failure_snapshot(self.schedule, self.path, self.environment, editable=True, days=days)
        include, exclude = (set(scope.get(key, "").split(",")) - {""} for key in ("filterin", "filterout"))
        return Context(self.data, snapshot, records(snapshot["annotations"]), (index, day, include, exclude))

    def edit(self, scope, fields, *, bulk):
        with locked_cache(self.cache):
            ctx = self.context(scope, bulk=bulk)
            result = ctx.annotations.copy()
            action = operation(ctx, fields)
            if action["operation"] == "add":
                ctx.add(action, week(time.time())["prior"][ctx.day], result)
            else:
                ctx.delete(action, result)
            # Only change the selected entries. Preserve site-specific fields,
            # unknown records and the distinction between missing and empty messages.
            raw = read_cache(self.cache)
            for log, name in ctx.annotations.keys() - result.keys():
                del raw[log][name]
                if not raw[log]:
                    del raw[log]
            for key, entry in result.items():
                if entry is ctx.annotations.get(key):
                    continue
                log, name = key
                bucket = raw.setdefault(log, {})
                record = bucket.setdefault(name, {}) if bulk else {}
                record["ERR_TYPE"] = entry["type"]
                if entry["has_message"]:
                    record["ERR_MSG"] = entry["message"]
                if entry["comment"]:
                    record["ERR_COMM"] = entry["comment"]
                record["ERR_COMM_DATE"] = entry["date"]
                bucket[name] = record
            # Ordinary edits must not consume the seven import rollback slots.
            publish_cache(self.cache, raw)


def operation(ctx, fields):
    adding = "add" in fields
    if adding == ("delete" in fields) or (adding and not ctx.day):
        raise ValueError("Choose one action and a reference day for additions.")
    allowed = ctx.daily if adding else ctx.known
    pattern = ""
    if ctx.index is None:
        # Current HTML sends repeated fields. Older clients also submit one
        # space-delimited field. Match entire values first for paths with spaces.
        choices = {}
        for key, entry in allowed.items():
            value = entry["log"] + "," + entry["test"]
            if value in choices:
                raise ValueError("Ambiguous log and test pair.")
            choices[value] = key
        selected = {}
        for value in fields.get("day_failures" if adding else "known_failures", []):
            for item in [value] if value in choices else value.split():
                if item not in choices:
                    raise ValueError("This selection is no longer available.")
                selected[choices[item]] = fields.get("comments", [""])[0]
        mode = "selected"
    else:
        prefix = "comm_" if adding else "ck_delete_"
        selected = {key: fields[prefix + item["test"]][0] for key, item in allowed.items()
                    if fields.get(prefix + item["test"], [""])[0]}
        submitted = {name[len(prefix):] for name, values in fields.items() if name.startswith(prefix) and values[0]}
        if submitted != {allowed[key]["test"] for key in selected}:
            raise ValueError("A selected test is no longer available.")
        if adding:
            mode = {"": "selected", "rd_add": "selected", "rd_add_alike": "same_message",
                    "rd_add_pattern": "pattern"}[fields.get("add_opt", [""])[0]]
            if mode == "pattern":
                pattern = fields.get("pattern_name", [""])[0]
                if not pattern or len(selected) != 1:
                    raise ValueError("Enter a diagnostic pattern and comment exactly one example.")
        else:
            mode = {"": "selected", "rd_delete": "selected", "rd_delete_alike_msg": "same_message",
                    "rd_delete_alike_com": "same_comment"}[fields.get("delete_opt", [""])[0]]
    if not selected:
        raise ValueError("Select at least one failure.")
    if adding:
        return {"operation": "add", "mode": mode, "comments": selected, "pattern": pattern}
    return {"operation": "delete", "mode": mode, "selected": list(selected)}


def import_known(root, source, destination):
    env = classic_environment(root)
    host = socket.gethostname().lower()
    server = env.get("WEB_SERVER", "").lower().split(":")[0]
    if not server or (server != host and not (host.startswith(server + ".") or server.startswith(host + "."))):
        raise ValueError("Run this import on the configured Classic web server.")
    origin = Campaign(source, env)
    target = Campaign(destination, env)
    if (origin.cache.resolve() == target.cache.resolve() or origin.cache.is_symlink()
            or not origin.cache.is_file()):
        raise ValueError("Use a distinct source cache without symbolic links.")
    original = read_cache(origin.cache)
    entries = records({"log": log, "test": test, "type": raw.get("ERR_TYPE"), "raw": raw}
                      for log, bucket in original.items() if isinstance(bucket, dict)
                      for test, raw in bucket.items() if isinstance(raw, dict))
    day = DAYS[time.localtime(time.time()).tm_wday]
    # The shared mapper rejects multiple logs for a basename. Reject the
    # inverse ambiguity too, before the mapper can collapse entries by log.
    for campaign, days in ((origin, DAYS), (target, (day,))):
        bindings = {}
        for row in campaign.data["rows"]:
            option = Path(row["options"]).name
            for weekday in days:
                log = row["logs"][weekday]
                if bindings.setdefault(log, option) != option:
                    raise ValueError("Ambiguous options for a shared log.")
    mapped, skipped = mapped_import(origin.data, entries, target.data, day, {})
    if not mapped:
        raise ValueError("No matching annotations to import. Destination unchanged.")
    result = {}
    for (log, test), item in mapped.items():
        result.setdefault(log, {})[test] = item["raw"]
    with locked_cache(target.cache):
        read_cache(target.cache)  # Refuse to overwrite unrecognized executable data.
        publish_cache(target.cache, result, generations=7)
    return len(mapped), skipped


def import_main(root):
    parser = argparse.ArgumentParser(description="Import Classic annotations by options-file basename.")
    parser.add_argument("-from", "--from", type=Path, dest="source", required=True)
    parser.add_argument("-to", "--to", type=Path, dest="destination", required=True)
    parser.add_argument("-help", action="help")
    args = parser.parse_args()
    try:
        count, skipped = import_known(root, args.source, args.destination)
    except (ValueError, OSError) as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1
    print(f"Imported {count} annotations. Skipped {skipped} unmatched annotations.")
    return 0
