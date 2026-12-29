"""Classic file-backed operations using the dashboard's annotation rules."""
import argparse
from pathlib import Path
import socket
import sys
import time

from cti.classic_annotations import digest, mapped_import, records
from lib.classic_annotation_logs import ClassicContext, log_revision
from lib.classic_data import DAYS, classic_environment, read_cache, read_schedule, schedule_payload
from lib.classic_exports import cache_directory, failure_snapshot, locked_cache, publish_cache, publish_import
from lib.cti_dashboard_metadata import week
from lib.cti_artifact_cgi import roots_from_env


def form_revision(ctx):
    # A diagnostic or comment can expand the edit across buckets. Bind the
    # editor to those cache records and to the summaries in its own selection.
    logs = {entry["log"] for entry in ctx.daily.values()}
    return digest([ctx.schedule, ctx.index, ctx.day, sorted(ctx.include), sorted(ctx.exclude),
                   ctx.snapshot["annotations"], ctx.all_daily, {log: log_revision(log) for log in logs}])


def bucket_index(rows, scope, day, previous, legacy):
    # Legacy CGI used literal '+' in report URLs and passed the decoded spaces
    # through its hidden fields. Prefer exact names, including real spaces.
    candidates = {}
    for index, row in enumerate(rows):
        expected = {"opt": row["options"], "view": row["view"]}
        if day:
            expected["log"] = row["logs"][day]
        if previous and scope.get("prev_log"):
            expected["prev_log"] = row["logs"][previous]
        if all(value == scope.get(key, "") for key, value in expected.items()):
            return index
        if legacy and all(value.replace("+", " ") == scope.get(key, "") for key, value in expected.items()):
            candidates[tuple(expected.items())] = index
    if len(candidates) != 1:
        raise ValueError("The selected options, view or log do not uniquely match this schedule.")
    fields, index = candidates.popitem()
    scope.update(fields)  # Redirect to the canonical, correctly encoded URL.
    return index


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

    def context(self, scope, *, bulk, legacy=False):
        day = scope.get("day") or None
        previous = scope.get("prev_day") or day
        index = None
        if bulk:
            if not day or Path(scope["file"]) != self.cache:
                raise ValueError("Specify the schedule's known-failure cache and reference day.")
        else:
            if Path(scope["cache_dir"]) != self.cache.parent:
                raise ValueError("The cache directory does not match the schedule.")
            index = bucket_index(self.data["rows"], scope, day, previous, legacy)
        days = {day, previous} - {None}
        snapshot = failure_snapshot(self.schedule, self.path, self.environment, editable=True,
                                    days=days, read_logs=False)
        include, exclude = (set(scope.get(key, "").split(",")) - {""} for key in ("filterin", "filterout"))
        return ClassicContext(self.data, snapshot, records(snapshot["annotations"]), (index, day, include, exclude))

    def edit(self, scope, fields, *, bulk, legacy=False):
        with locked_cache(self.cache):
            # Daily refresh uses a different lock. Detect a concurrent swap
            # while verifying the summaries, including a reclassification.
            daily = self.cache.with_name(f"errors.{scope['day']}.cache") if scope.get("day") else None
            generation = log_revision(daily) if daily else None
            ctx = self.context(scope, bulk=bulk, legacy=legacy)
            if not legacy and fields.get("revision") != [form_revision(ctx)]:
                raise StaleForm("This editor is out of date. Reload the page and review the selection.")
            result = ctx.annotations.copy()
            action = operation(ctx, fields)
            if action["operation"] == "add":
                ctx.add(action, week(time.time())["prior"][ctx.day], result)
            else:
                ctx.delete(action, result)
            # Already-open CGI forms have no revision. Accept a new note,
            # but never let one remove, replace or expand into other notes.
            if legacy and (action["mode"] != "selected" or any(
                    result.get(key) is not item for key, item in ctx.annotations.items())):
                raise StaleForm("Reload this older form to change or expand annotations.")
            if daily and log_revision(daily) != generation:
                raise StaleForm("The daily cache changed during verification. Reload the editor.")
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


class StaleForm(ValueError):
    """The operator saw a different set of annotations or failures."""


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


def import_entries(data):
    """Check the entire input before mapping or replacing any destination."""
    for log, bucket in data.items():
        if log == "TIME_STAMP" and isinstance(bucket, str):
            continue
        if not isinstance(log, str) or not log.strip() or not isinstance(bucket, dict):
            raise ValueError("Invalid source annotation bucket.")
        for name, raw in bucket.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(raw, dict):
                raise ValueError("Invalid source annotation record.")
            kind = raw.get("ERR_TYPE")
            if not isinstance(kind, str) or not kind.strip():
                raise ValueError(f"Missing failure type for {name}.")
            for field in ("ERR_MSG", "ERR_COMM", "ERR_COMM_DATE"):
                if raw.get(field) is not None and not isinstance(raw[field], str):
                    raise ValueError(f"Invalid {field} for {name}.")
            yield {"log": log, "test": name, "type": kind, "raw": raw}


def import_known(root, source, destination):
    env = classic_environment(root)
    host = socket.gethostname().lower()
    server = env.get("WEB_SERVER", "").lower().split(":")[0]
    if not server or (server != host and not (host.startswith(server + ".") or server.startswith(host + "."))):
        raise ValueError("Run this import on the configured Classic web server.")
    origin = Campaign(source, env)
    target = Campaign(destination, env)
    if origin.cache.is_symlink() or not origin.cache.is_file():
        raise ValueError("Use a distinct source cache without symbolic links.")
    entries = records(import_entries(read_cache(origin.cache)))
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
    publish_import(origin.cache, target.cache, result)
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
