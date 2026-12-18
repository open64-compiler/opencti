"""Review and commit Classic annotation changes in the local dashboard store."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import time
from urllib.parse import parse_qs, urlencode

from lib.cti_dashboard_metadata import week

from .api import APIError, Route
from .classic_failures import accepted_code, bucket_id, read_snapshot, valid_digest, validate_annotations
from .classic_schedules import DAYS, NAME, read_log
from .snapshots import read_regular
from .store import atomic_write
from tools.cti_session.dashboard import link as terminal_link

WEEKDAYS = DAYS[:-1]
SCHEMA = "opencti.classic-annotations/v1"
MAX_SELECTION = 35
# Mirrors CTI_lib::cmp_err_msg, including its two-message search and group comparison.
DIAGNOSTICS = tuple(re.compile(pattern + " " + pattern) for pattern in (
    r"\(\d+\)\s+0x\S+\s+(\S+\s+\+)\s+0x\S+\s+(\[\S+\])",
    r"(\S+) \d+ (.+\(coredump\))",
    r".+?(/opt/aCC).+?(/include).+?",
    r"(Error: The offset-to-top entry).+?(virtual base).+?",
    r"(Error: The offset in the pointer to member).+?(was).+?",
    r".+?(Error: attempt to move).+?(backwards).*",
    r"(openCC INTERNAL ERROR: )\S+ (returned non-zero status) \d+",
    r".+?GROUPS(\S+?) line(.+?)",
    r"\S*/tmp/\S+\.s:\d+(: )(.*)",
    r"\S*\.s:\d+: (Error: symbol )\S+( is already defined)",
))
PATTERN_MATCH = """
import json, re, sys
try:
    pattern, messages = json.load(sys.stdin)
    regex = re.compile(pattern)
    print(json.dumps([i for i, message in enumerate(messages) if regex.search(message)]))
except re.error:
    sys.exit(2)
"""


def bad(message):
    return APIError(400, "invalid_classic_annotation", message)


def conflict(message):
    return APIError(409, "classic_annotation_conflict", message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


def entry_key(entry):
    return entry["log"], entry["test"]


def records(entries):
    return {entry_key(entry): entry for entry in entries}


def ordered(entries):
    return [entries[key] for key in sorted(entries)]


def case_id(entry):
    return digest(entry_key(entry))[:32]


def same_diagnostic(first, second):
    if not first or not second or first == "0" or second == "0" or first == second:
        return True
    combined = first + " " + second
    for pattern in DIAGNOSTICS:
        match = pattern.search(combined)
        if match and match[1] + match[2] == match[3] + match[4]:
            return True
    return False


def known_failure(entry, annotations, logs):
    return any(
        (entry["has_message"] and entry["message"] not in ("", "0") and same_diagnostic(mark["message"], entry["message"]))
        if mark["has_message"] and mark["message"] not in ("", "0") else mark["type"] == entry["type"]
        for log in logs if (mark := annotations.get((log, entry["test"]))) is not None
    )


def match_pattern(pattern, entries):
    # Run browser-supplied patterns in a short-lived process so a slow match
    # cannot hold the interpreter or an HTTP worker indefinitely.
    messages = [(entry_key(entry), entry["message"]) for entry in entries if entry["has_message"]]
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c", PATTERN_MATCH],
            input=canonical([pattern, [message for _, message in messages]]), capture_output=True, timeout=2,
        )
    except subprocess.TimeoutExpired as exc:
        raise bad("The diagnostic pattern took too long. Use a more specific pattern.") from exc
    except OSError as exc:
        raise APIError(503, "pattern_worker_unavailable", "The diagnostic pattern worker is unavailable.") from exc
    if result.returncode:
        raise bad("Invalid Python regular expression for the diagnostic pattern.")
    matches = {messages[i][0] for i in json.loads(result.stdout)}
    if pattern == "no core dump":
        matches.update(entry_key(entry) for entry in entries if not entry["has_message"])
    return matches


def parse_scope(query):
    try:
        params = parse_qs(query, max_num_fields=4, strict_parsing=True, keep_blank_values=True) if query else {}
        if any(key not in {"bucket", "day", "filterin", "filterout"} or len(values) != 1 or len(values[0]) > 1024
               for key, values in params.items()):
            raise ValueError
        values = {key: values[0] for key, values in params.items()}
        bucket = values.get("bucket")
        day = values.get("day")
        if day is not None and day not in WEEKDAYS:
            raise ValueError
    except ValueError as exc:
        raise bad("Choose a registered bucket, weekday and failure-code filters.") from exc
    if bucket is not None and not valid_digest(bucket):
        raise conflict("This bucket link is outdated. Reopen the editor from the current failure report.")
    return (bucket, day,
            set(values.get("filterin", "").split(",")) - {""},
            set(values.get("filterout", "").split(",")) - {""})


def normalize_operation(body):
    kind = body.get("operation")
    mode = body.get("mode")
    if kind == "add":
        comments = body.get("comments")
        pattern = body.get("pattern")
        if (set(body) != {"operation", "mode", "comments", "pattern"}
                or mode not in ("selected", "same_message", "pattern")
                or not isinstance(comments, dict) or not 1 <= len(comments) <= MAX_SELECTION
                or any(not re.fullmatch(r"[0-9a-f]{32}", key) or not isinstance(value, str) or len(value) > 500
                       or any(ord(char) < 32 and char not in "\n\t" for char in value)
                       for key, value in comments.items())
                or not isinstance(pattern, str) or len(pattern) > 256
                or (mode == "pattern" and (not pattern or len(comments) != 1))
                or (mode != "pattern" and pattern)):
            raise bad("Add requires selected failures and one comment for a pattern.")
        return body
    if kind == "delete":
        selected = body.get("selected")
        if (set(body) != {"operation", "mode", "selected"} or mode not in ("selected", "same_message", "same_comment")
                or not isinstance(selected, list) or not 1 <= len(selected) <= MAX_SELECTION
                or any(not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key) for key in selected)):
            raise bad("Select saved annotations to remove.")
        return body
    if kind == "import" and set(body) == {"operation", "source"}:
        source = body["source"]
        if isinstance(source, str) and NAME.fullmatch(source):
            return body
    raise bad("Choose an annotation operation and supply its required fields.")


class Context:
    """Map opaque case IDs to scheduled logs in one verified failure export."""

    def __init__(self, schedule, snapshot, annotations, scope):
        self.schedule, self.snapshot, self.annotations = schedule, snapshot, annotations
        self.index, self.day, self.include, self.exclude = scope
        if self.index is not None and self.index >= len(schedule["rows"]):
            raise bad("This bucket is unavailable.")
        self.rows = list(zip(schedule["rows"], snapshot["buckets"]))
        self.all_daily = {}
        self.cells = {}
        if self.day:
            for index, (_, bucket) in enumerate(self.rows):
                cell = bucket["cells"][self.day]
                self.cells[cell["log"]] = cell
                for entry in cell["failures"]:
                    item = {key: value for key, value in entry.items() if key != "known"}
                    item["log"] = cell["log"]
                    self.all_daily[case_id(item)] = (index, item)
        self.daily = {key: entry for key, (index, entry) in self.all_daily.items()
                      if (self.index is None or index == self.index or entry["log"] == self.rows[self.index][0]["logs"][self.day])
                      and accepted_code(entry, self.include, self.exclude)}
        logs = self.bucket_logs() if self.index is not None else None
        self.known = {case_id(entry): entry for entry in annotations.values()
                      if (logs is None or entry["log"] in logs) and accepted_code(entry, self.include, self.exclude)}

    def bucket_logs(self):
        selected = self.rows[self.index][0]
        return {row["logs"][day] for row, _ in self.rows for day in WEEKDAYS
                if (row["options"], row["view"]) == (selected["options"], selected["view"])}

    def related(self, log):
        return {row["logs"][day] for row, bucket in self.rows for day in bucket["days"]
                if row["logs"][self.day] == log}

    def verify(self, entries):
        by_log = {}
        for entry in entries:
            log = entry["log"]
            if log not in by_log:
                observed = read_log(log, identify=True)
                if not observed.digest or observed.digest != self.cells[log]["sha256"]:
                    raise conflict("A selected log has changed. Refresh the Classic export before adding annotations.")
                by_log[log] = observed.failures or {}
            if by_log[log].get(entry["test"]) != entry["type"]:
                raise conflict("A selected failure no longer matches its log. Refresh the Classic export.")

    def selection(self, keys, allowed):
        if not set(keys) <= allowed.keys():
            raise conflict("The selected cases are unavailable. Reload the editor and select them again.")
        return [allowed[key] for key in sorted(set(keys))]

    def add(self, action, date, result):
        comments = action["comments"]
        selected = self.selection(comments, self.daily)
        mode = action["mode"]
        if self.index is not None and any(not value.strip() or value == "0" for value in comments.values()):
            raise bad("Enter a comment for each selected failure in this bucket.")
        if self.index is None and mode != "selected":
            raise bad("Open a specific bucket to match diagnostics across its reference day.")
        changes = {entry_key(entry): (entry, comments[case_id(entry)], True) for entry in selected}
        daily = [entry for _, entry in self.all_daily.values()]
        if mode == "same_message":
            alike = {}
            for entry in selected:
                if entry["has_message"]:
                    message, comment = entry["message"], comments[case_id(entry)]
                    if message in alike and alike[message] != comment:
                        raise bad("Use one comment for seeds with the same diagnostic.")
                    alike[message] = comment
            for entry in daily:
                if entry["has_message"] and entry["message"] in alike:
                    changes[entry_key(entry)] = entry, alike[entry["message"]], entry_key(entry) in changes
        elif mode == "pattern":
            pattern = action["pattern"]
            matching = match_pattern(pattern, daily)
            for entry in daily:
                if entry_key(entry) in matching:
                    comment = next(iter(comments.values())) if entry["has_message"] else pattern
                    changes[entry_key(entry)] = entry, comment, entry_key(entry) in changes
        self.verify([entry for entry, _, _ in changes.values()])
        for entry, comment, seed in changes.values():
            if self.index is not None:
                related = self.bucket_logs() if seed else self.related(entry["log"])
                for log in related:
                    result.pop((log, entry["test"]), None)
            prior = result.get(entry_key(entry), {})
            result[entry_key(entry)] = {**entry, "comment": comment or prior.get("comment", ""), "date": date}

    def delete(self, action, result):
        selected = self.selection(action["selected"], self.known)
        selected_keys = {entry_key(entry) for entry in selected}
        if self.index is not None:
            tests = {entry["test"] for entry in selected}
            related = self.bucket_logs()
            selected_keys = {(log, test) for log, test in result if log in related and test in tests}
        mode = action["mode"]
        if self.index is None and mode != "selected":
            raise bad("Open a specific bucket to expand a deletion by diagnostic or comment.")
        if mode != "selected":
            field = "message" if mode == "same_message" else "comment"
            eligible = (lambda entry: entry["has_message"]) if field == "message" else (lambda entry: bool(entry["comment"]))
            values = {result[key][field] for key in selected_keys if eligible(result[key])}
            selected_keys.update(key for key, entry in result.items() if eligible(entry) and entry[field] in values)
        for key in selected_keys:
            result.pop(key)


def mapped_import(source, entries, destination, day, codes):
    source_logs = {row["logs"][weekday]: Path(row["options"]).name
                   for row in source["rows"] for weekday in WEEKDAYS}
    targets = {}
    for row in destination["rows"]:
        option = Path(row["options"]).name
        targets.setdefault(option, set()).add(row["logs"][day])
    used = {}
    result = {}
    skipped = 0
    for entry in entries.values():
        option = source_logs.get(entry["log"])
        if option not in targets:
            skipped += 1
            continue
        if len(targets[option]) != 1 or used.setdefault(option, entry["log"]) != entry["log"]:
            raise conflict("Import has ambiguous log bindings for options file " + option + ".")
        imported = {**entry, "log": next(iter(targets[option])), "code": codes.get(entry["type"])}
        result[entry_key(imported)] = imported
    return result, skipped


class ClassicAnnotations:
    def __init__(self, failures, root):
        self.failures = failures
        self.root = root / "classic-annotations"
        self.paths = {}
        for name, path in failures.paths.items():
            snapshot = read_snapshot(path, self.schedule(name))
            if "annotations" in snapshot:
                self.paths[name] = self.root / (name + ".json")
        if not self.paths:
            raise ValueError("Classic annotations require a registered --editable-failures export.")
        if len({name.lower() for name in self.paths}) != len(self.paths):
            raise ValueError("Editable Classic schedule names must be distinct on case-insensitive filesystems.")
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise ValueError("Classic annotations require a private local state directory.")
        failures.editor = self

    def schedule(self, name):
        return self.failures.schedules.schedules[name]

    def snapshot(self, name):
        data = self.failures.snapshot(name)
        if "annotations" not in data:
            raise conflict("Restore the editable export for this schedule.")
        return data

    def binding(self, name):
        schedule = self.schedule(name)
        return digest([schedule["schedule"], [(row["options"], row["view"], row["logs"]) for row in schedule["rows"]]])

    def saved(self, name, snapshot):
        try:
            state = json.loads(read_regular(self.paths[name]))
        except FileNotFoundError:
            return 0, records(snapshot["annotations"])
        except (OSError, ValueError, RecursionError) as exc:
            raise APIError(503, "classic_annotations_unavailable", "Saved Classic annotations could not be loaded.") from exc
        try:
            if (not isinstance(state, dict) or set(state) != {"schema", "binding", "revision", "annotations"}
                    or state["schema"] != SCHEMA or state["binding"] != self.binding(name)
                    or type(state["revision"]) is not int or state["revision"] < 0):
                raise ValueError
            validate_annotations(state["annotations"])
        except ValueError as exc:
            raise conflict("Saved annotations do not match this schedule registration. Restore the matching local state.") from exc
        return state["revision"], records(state["annotations"])

    @contextmanager
    def lock(self):
        descriptor = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def overlay(self, name, data):
        if "annotations" not in data:
            raise conflict("Restore the editable export for this schedule.")
        _, annotations = self.saved(name, data)
        for bucket in data["buckets"]:
            cells = bucket["cells"]
            logs = {cell["log"] for cell in cells.values()}
            active = {cells[day]["log"] for day in bucket["days"]}
            bucket["known"] = sorted((entry for entry in annotations.values() if entry["log"] in logs),
                                     key=lambda entry: (entry["test"], entry["log"]))
            for cell in cells.values():
                for entry in cell["failures"]:
                    entry["known"] = known_failure(entry, annotations, active)

    @staticmethod
    def context(schedule, data, annotations, scope):
        """Resolve the saved browser scope anew on read, preview and locked apply."""
        bucket, day, include, exclude = scope
        index = None
        if bucket is not None:
            matches = [i for i, row in enumerate(schedule["rows"]) if bucket_id(schedule, row) == bucket]
            if len(matches) != 1:
                raise conflict("This bucket changed or is ambiguous. Reopen the editor from the current failure report.")
            index = matches[0]
        return Context(schedule, data, annotations, (index, day, include, exclude))

    def view(self, name, scope):
        data = self.snapshot(name)
        revision, current = self.saved(name, data)
        schedule = self.schedule(name)
        ctx = self.context(schedule, data, current, scope)
        return {
            "title": schedule["title"], "revision": revision, "day": ctx.day, "bucket": scope[0],
            "buckets": [{"id": bucket_id(schedule, row), "options": Path(row["options"]).name, "tag": row["tag"]}
                        for row in schedule["rows"]],
            "daily": self.reference_rows(name, ctx),
            "known": [self.label(entry, schedule) for entry in sorted(ctx.known.values(), key=entry_key)],
            "sources": [{"id": source, "title": self.schedule(source)["title"]} for source in self.paths if source != name],
            "back": "/classic-failures?" + urlencode({"schedule": name, "known_failures": 1}),
        }

    def reference_rows(self, name, ctx):
        classic_url = self.failures.schedules.classic_url
        bindings = self.failures.bindings()
        observed = {log: read_log(log, identify=True) for log in {entry["log"] for entry in ctx.daily.values()}}
        rows = []
        for entry in sorted(ctx.daily.values(), key=entry_key):
            path, test = entry_key(entry)
            live = observed[path]
            valid = bool(live.digest and live.digest == ctx.cells[path]["sha256"]
                         and (live.failures or {}).get(test) == entry["type"])
            binding = bindings.get((path, test)) if valid else None
            details = self.failures.details
            detail = details.href(name, path, live.digest, test) if valid and details else None
            if not detail and valid and classic_url:
                detail = classic_url.rstrip("/") + "/cgi-bin/chk_test_errors.cgi?" + urlencode({"log": path, "arg": test})
            annotation = self.label(entry, ctx.schedule)
            annotation.update(
                verified=valid,
                detail=detail,
                terminal=terminal_link(binding[1]) if binding and binding[0] == live.digest else None,
                known=known_failure(entry, ctx.annotations, ctx.related(path)),
            )
            rows.append(annotation)
        return rows

    def label(self, entry, schedule):
        owner = next((row for row in schedule["rows"] if entry["log"] in row["logs"].values()), None)
        label = f"{Path(owner['options']).name} / {owner['tag']}" if owner else Path(entry["log"]).name
        days = [day.title() for day in WEEKDAYS if owner and owner["logs"][day] == entry["log"]]
        slot = days[0] if len(days) == 1 else "Shared weekday log" if days else ""
        return {"id": case_id(entry), "bucket": label, "slot": slot, "test": entry["test"], "type": entry["type"],
                "code": entry["code"], "message": entry["message"], "comment": entry["comment"], "date": entry["date"]}

    def plan(self, name, scope, action):
        schedule = self.schedule(name)
        data = self.snapshot(name)
        revision, current = self.saved(name, data)
        result, skipped = dict(current), 0
        ctx = self.context(schedule, data, current, scope)
        kind = action["operation"]
        inputs = []
        dates = week(int(time()))
        if kind == "add":
            if ctx.day is None:
                raise bad("Select a reference day to add failures.")
            ctx.add(action, dates["prior"][ctx.day], result)
            inputs = sorted((log, cell["sha256"]) for log, cell in ctx.cells.items())
        elif kind == "delete":
            ctx.delete(action, result)
        else:
            source = action["source"]
            if source == name or source not in self.paths:
                raise bad("Choose another registered editable Classic schedule.")
            source_revision, source_entries = self.saved(source, self.snapshot(source))
            inputs = [self.binding(source), source_revision, ordered(source_entries)]
            result, skipped = mapped_import(self.schedule(source), source_entries, schedule,
                                            dates["headers"][0][:3].lower(), data["codes"])
        changed = [{"before": self.label(current[key], schedule) if key in current else None,
                    "after": self.label(result[key], schedule) if key in result else None}
                   for key in sorted(current.keys() | result.keys()) if current.get(key) != result.get(key)]
        review = digest([self.binding(name), revision, scope[0], ctx.day, ordered(current), ordered(result), action, inputs, skipped])
        return {"review": review, "changes": changed, "skipped": skipped}, current, result, revision

    def write(self, name, scope, body, apply):
        review = body.pop("review", None) if apply else None
        if apply and not valid_digest(review):
            raise bad("Review the proposed changes before applying them.")
        action = normalize_operation(body)
        if not apply:
            change, _, _, _ = self.plan(name, scope, action)
            return change
        try:
            with self.lock():
                change, current, result, revision = self.plan(name, scope, action)
                if review != change["review"]:
                    raise conflict("The annotation list or matching failures changed. Preview the operation again.")
                if change["changes"]:
                    state = {"schema": SCHEMA, "binding": self.binding(name)}
                    if action["operation"] == "import":
                        # Retain the destination immediately before replacement, even on its first save.
                        previous = {**state, "revision": revision, "annotations": ordered(current)}
                        atomic_write(self.paths[name].with_suffix(".before-import.json"), canonical(previous), mode=0o600)
                    updated = {**state, "revision": revision + 1, "annotations": ordered(result)}
                    atomic_write(self.paths[name], canonical(updated), mode=0o600)
                    revision += 1
                return {"revision": revision, "changed": len(change["changes"])}
        except OSError as exc:
            raise APIError(503, "classic_annotation_write_failed", "The local annotation store could not save this change.") from exc

    def resolve(self, path, query):
        match = re.fullmatch(r"/v1/classic-annotations/([a-zA-Z0-9_-]{1,64})(?:/(preview|apply))?", path)
        if not match or match[1] not in self.paths:
            return None
        name, action = match.groups()
        scope = parse_scope(query)
        if action:
            return Route(write=lambda body: self.write(name, scope, body, action == "apply"), json_body=True)
        return Route(read=lambda: self.view(name, scope))
