"""Filter read-only Classic failure exports and preserve case identity for triage."""

from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from lib.cti_dashboard_metadata import week
from tools.cti_session.dashboard import link as terminal_link

from .api import APIError, Payload, Route
from .classic_schedules import DAY, DAYS, NAME, absolute, read_log
from .records import SHA256, identity
from .snapshots import read_regular

BOOLEANS = {"known_failures", "only_known_failures", "old_log", "show_setup", "show_version",
            "show_rerun", "suppress_no_fails", "cellcolor", "full_known_failures", "ascii"}
LISTS = {"filterin", "filterout", "bucketin", "bucketout"}
FIELDS = BOOLEANS | LISTS | {"bucketsort", "sortresby", "limit"}
DEFAULTS = {"known_failures": False, "only_known_failures": False, "old_log": False, "show_setup": False,
            "show_version": False, "show_rerun": True, "suppress_no_fails": False, "cellcolor": True,
            "full_known_failures": False, "ascii": False}


def read_filters(query, defaults):
    filters = {**DEFAULTS, **defaults, **{key: "" for key in LISTS},
               "bucketsort": "default", "sortresby": "", "limit": 12}
    try:
        fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=len(FIELDS)) if query else {}
        for key, values in fields.items():
            if key not in FIELDS or len(values) != 1 or len(values[0]) > 1024:
                raise ValueError
            value = values[0]
            if key in BOOLEANS:
                if value not in {"0", "1"}:
                    raise ValueError
                filters[key] = value == "1"
            elif key == "limit":
                if not value.isdecimal() or not 1 <= int(value) <= 1000:
                    raise ValueError
                filters[key] = int(value)
            elif key == "bucketsort" and value not in {"default", "options", "view"}:
                raise ValueError
            else:
                filters[key] = value
    except ValueError as exc:
        raise APIError(400, "invalid_failure_filters", "Invalid Classic failure filters.") from exc
    if filters["only_known_failures"]:
        filters["known_failures"] = True
    return filters


def validate_entry(entry, daily=False, *, annotation=False, editable=False):
    fields = {"test", "type", "code", "message", "comment", "date"}
    if daily:
        fields.add("known")
    if annotation:
        fields.add("log")
    if editable:
        fields.add("has_message")
    if (not isinstance(entry, dict) or set(entry) != fields
            or any(not isinstance(entry[key], str) for key in fields - {"code", "known", "has_message"})
            or (entry["code"] is not None and not isinstance(entry["code"], str))
            or (editable and type(entry["has_message"]) is not bool)
            or (daily and type(entry["known"]) is not bool)):
        raise ValueError("Invalid Classic failure entry")
    if annotation:
        absolute(entry["log"])


def load_snapshot(path, schedule):
    return validate_snapshot(json.loads(read_regular(path)), schedule)


def validate_snapshot(data, schedule):
    schema = data.get("schema") if isinstance(data, dict) else None
    editable = schema == "opencti.classic-failures/v2"
    fields = {"schema", "schedule", "cache_dir", "known_failures", "hide_known", "buckets"}
    if editable:
        fields.update(("annotations", "codes"))
    if (schema not in ("opencti.classic-failures/v1", "opencti.classic-failures/v2") or set(data) != fields
            or data["schedule"] != schedule["schedule"]
            or any(type(data[key]) is not bool for key in ("known_failures", "hide_known"))
            or not isinstance(data["buckets"], list) or len(data["buckets"]) != len(schedule["rows"])):
        raise ValueError("Expected a failure export for the registered Classic schedule")
    absolute(data["cache_dir"])
    if editable:
        validate_annotations(data["annotations"])
        if (not isinstance(data["codes"], dict) or any(not isinstance(code, str) for code in data["codes"].values())):
            raise ValueError("Expected a Classic result-code map")
    for row, bucket in zip(schedule["rows"], data["buckets"]):
        if (not isinstance(bucket, dict) or set(bucket) != {"options", "view", "days", "keywords", "known", "cells"}
                or bucket["options"] != row["options"] or bucket["view"] != row["view"]
                or not isinstance(bucket["days"], list) or any(day not in DAYS[:-1] for day in bucket["days"])
                or not isinstance(bucket["keywords"], list) or any(not isinstance(item, str) for item in bucket["keywords"])
                or not isinstance(bucket["known"], list) or not isinstance(bucket["cells"], dict)
                or bucket["cells"].keys() != set(DAYS[:-1])):
            raise ValueError("Failure export buckets must match the registered schedule")
        for entry in bucket["known"]:
            validate_entry(entry, daily=False)
        for day, cell in bucket["cells"].items():
            if (not isinstance(cell, dict) or set(cell) != {"log", "failures", "status", "sha256", "reruns"}
                    or cell["log"] != row["logs"][day] or not isinstance(cell["status"], list)
                    or not isinstance(cell["failures"], list) or not isinstance(cell["reruns"], list)
                    or (cell["sha256"] is not None and not valid_digest(cell["sha256"]))):
                raise ValueError("Invalid Classic failure log binding")
            for path_name in cell["reruns"]:
                absolute(path_name)
            for entry in cell["failures"]:
                validate_entry(entry, daily=True, editable=editable)
    return data


def validate_annotations(entries):
    if not isinstance(entries, list):
        raise ValueError("Expected an array of Classic annotations")
    keys = set()
    for entry in entries:
        validate_entry(entry, annotation=True, editable=True)
        key = entry["log"], entry["test"]
        if key in keys:
            raise ValueError("Duplicate Classic annotation")
        keys.add(key)


def read_snapshot(path, schedule):
    try:
        return load_snapshot(path, schedule)
    except (OSError, ValueError, RecursionError) as exc:
        raise APIError(503, "classic_export_unavailable", "The Classic failure export could not be read.") from exc


def valid_digest(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def load_links(path, classic_url):
    data = json.loads(read_regular(path))
    if not isinstance(data, dict) or data.get("schema") != "cti-dashboard-links/v1" or not isinstance(data.get("failures"), list):
        raise ValueError("Expected an exported dashboard link catalog")
    entries, ids = {}, set()
    for item in data["failures"]:
        if (not isinstance(item, dict) or not valid_digest(item.get("id")) or not valid_digest(item.get("log_sha256"))
                or any(not isinstance(item.get(key), str) for key in ("log", "test", "dashboard_url"))):
            raise ValueError("Invalid registered Classic debugging link")
        if item["id"] in ids:
            raise ValueError("Duplicate Classic debugging registration")
        ids.add(item["id"])
        if classic_url and item["dashboard_url"].rstrip("/") == classic_url.rstrip("/"):
            key = (absolute(item["log"]), item["test"])
            if key in entries:
                raise ValueError("Ambiguous Classic debugging link")
            entries[key] = item["log_sha256"], item["id"]
    return entries


def bucket_id(schedule, row):
    """Bind an editor link to the registered bucket, independent of row order."""
    return identity("classic-annotation-bucket", [schedule["schedule"], row["options"], row["view"], row["logs"]])


def accepted_code(entry, include, exclude):
    code = entry["code"]
    # Classic retains unmapped result tags even when a code filter is selected.
    return code is None or ((not include or code in include) and code not in exclude)


def selected_bucket(row, bucket, include, exclude):
    keys = {Path(row["options"]).name, row["view"], *bucket["keywords"]}
    return (not include or bool(keys & include)) and not bool(keys & exclude)


def grouped_known(schedule, data, filters):
    chosen = {key: set(filters[key].split(",")) if filters[key] else set() for key in LISTS}
    overall, by_options = Counter(), defaultdict(Counter)
    for row, bucket in zip(schedule["rows"], data["buckets"]):
        if not selected_bucket(row, bucket, chosen["bucketin"], chosen["bucketout"]):
            continue
        options = Path(row["options"]).name
        for item in bucket["known"]:
            comment = " ".join(item["comment"].split())
            if not item["code"] or not comment or not accepted_code(item, chosen["filterin"], chosen["filterout"]):
                continue
            key = item["code"], comment
            overall[key] += 1
            by_options[options][key] += 1

    def entries(counts):
        return [{"code": code, "comment": comment, "count": count}
                for (code, comment), count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]

    return {"overall": entries(overall),
            "options": [{"name": option, "groups": entries(counts)} for option, counts in sorted(by_options.items())]}


def group_report(groups):
    """Export the overall and per-options counts without temporary files."""
    lines = []
    for section in [{"name": "All options files", "groups": groups["overall"]}, *groups["options"]]:
        lines.append(" ".join(section["name"].split()) + ":")
        for row in section["groups"]:
            code = " ".join(row["code"].split())
            lines.append(f'{row["count"]:7d} {code}    {row["comment"]}')
        lines.append("====================")
    return Payload(("\n".join(lines) + "\n").encode(), "text/plain; charset=utf-8",
                   headers=(("Content-Disposition", 'attachment; filename="known-failure-groups.txt"'),))


def sort_failures(entries, selection):
    if selection == "ALPHABETIC":
        return sorted(entries, key=lambda item: item["test"])

    def classic_key(item):
        markers = tuple(rank for rank, value in ((2, item["marked_unknown"]), (1, item["regression"])) if value)
        message = item["message"].replace('"', "")
        return markers, bool(message), message, item["test"]

    if selection:
        priorities = {code: order for order, code in enumerate(selection.split(","))}
        return sorted(entries, key=lambda item: (priorities.get(item["code"], len(priorities) + 1), classic_key(item)))
    return sorted(entries, key=classic_key, reverse=True)


def page_data(name, schedule, data, filters, classic_url, bindings, now, editable=False, details=None, files=None,
              *, refreshable=False):
    headers = week(now)["headers"]
    today = headers[0][:3].lower()
    parsed = {}

    def log(path):
        if path not in parsed:
            parsed[path] = read_log(path, identify=True)
        return parsed[path]

    def classic(page, **params):
        # A private refresh must never send edits to the unrelated shared cache.
        if refreshable and page in {"show-failures", "update_cache", "update_known_failures", "update_all_known_failures"}:
            return None
        # A native definition has no executable .sched counterpart.
        if classic_url and (schedule["schema"] == "opencti.classic-schedule/v1" or "sched" not in params):
            return f"{classic_url.rstrip('/')}/cgi-bin/{page}.cgi?{urlencode(params)}"
        return None

    def artifact(role, path="", parent="", digest=""):
        return files(name, role, path, parent, digest) if files else None

    schedule_path = schedule["schedule"]
    cache_dir = data["cache_dir"]
    current = any(item.modified is not None and now - item.modified < DAY
                  for item in (log(row["logs"][today]) for row in schedule["rows"]))
    headers = headers[:7] if current else headers[1:]
    days = [label[:3].lower() for label in headers]
    first_day = days[0]
    if filters["only_known_failures"]:
        headers, days = [], []

    def editor(**params):
        filters_for_editor = {key: filters[key] for key in ("filterin", "filterout") if filters[key]}
        report = urlencode({key: int(value) if isinstance(value, bool) else value
                            for key, value in filters.items() if key != "ascii" and value != ""})
        return "/classic-known-failures?" + urlencode({"schedule": name, **params, **filters_for_editor, "report": report})

    def failure_cache(day):
        return f"{cache_dir}/errors.{day}.cache"

    columns = [{
        "day": day, "label": label[:3] if filters["old_log"] else label,
        "version": next((log(row["logs"][day]).version for row in schedule["rows"] if log(row["logs"][day]).version), "")
        if filters["show_version"] else "",
        "cache": artifact("daily-cache", day) or classic("get-options-file", day=day, file=failure_cache(day), sched=schedule_path),
        "refresh": classic("update_cache", day=day, file=failure_cache(day), sched=schedule_path,
                           **({"old_log": "OK"} if filters["old_log"] else {})),
    } for day, label in zip(days, headers)]
    chosen = {key: set(filters[key].split(",")) if filters[key] else set() for key in LISTS}
    hide_known = data["hide_known"] or "KF" in chosen["filterout"]
    sort = filters["bucketsort"]
    pairs = list(enumerate(zip(schedule["rows"], data["buckets"])))
    if sort != "default":
        first, second = ("options", "view") if sort == "options" else ("view", "options")
        pairs.sort(key=lambda item: (item[1][0][first], item[1][0][second]))
    rows, filtered, suppressed = [], 0, 0
    for index, (row, bucket) in pairs:
        if not selected_bucket(row, bucket, chosen["bucketin"], chosen["bucketout"]):
            filtered += 1
            continue
        opts = {"opt": row["options"], "view": row["view"], "cache_dir": cache_dir, "sched": schedule_path}
        opts.update({key: filters[key] for key in ("filterin", "filterout") if filters[key]})
        if filters["sortresby"] == "ALPHABETIC":
            opts["sortresby"] = "ALPHABETIC"
        known = [item for item in bucket["known"] if accepted_code(item, chosen["filterin"], chosen["filterout"])]
        most_recent = today if current else next((day for day in days if day in bucket["days"]), "")
        cells, has_failures = [], False
        for column, day in enumerate(days):
            if day not in bucket["days"]:
                cells.append(None)
                continue
            cell = bucket["cells"][day]
            path = cell["log"]
            observed = log(path)
            status = observed.status
            if not filters["old_log"] and observed.modified is not None and abs(observed.modified - (now - (column + 1) * DAY)) > 4 * DAY:
                status = "outdated"
            if current and day == today and observed.modified is not None and now - observed.modified >= DAY:
                # Classic hides the previous week's slot here by moving the old log aside.
                status = "setup"
            previous_day = next((prior for prior in days[column + 1:]
                                 if str((bucket["cells"][prior]["status"] or [None])[0]) in {"0", "1"}), None)
            previous = bucket["cells"][previous_day] if previous_day else None
            prior_types = {entry["test"]: entry["type"] for entry in previous["failures"]} if previous else {}
            failures = []
            alphabetical = filters["sortresby"] == "ALPHABETIC"
            known_count = 0
            exact_log = bool(observed.digest and cell["sha256"] == observed.digest)
            live_failures = observed.failures or {}
            cached_failures = {entry["test"]: entry["type"] for entry in cell["failures"]}
            stale = cached_failures != live_failures or (bool(cached_failures) and not exact_log)
            for entry in cell["failures"]:
                test = entry["test"]
                if status in {"setup", "outdated"} and not filters["old_log"]:
                    continue
                if not accepted_code(entry, chosen["filterin"], chosen["filterout"]):
                    continue
                known_count += int(entry["known"])
                if entry["known"] and hide_known:
                    continue
                verified = exact_log and live_failures.get(test) == entry["type"]
                detail = details(name, path, observed.digest, test) if verified and details else None
                if not detail and verified:
                    detail = classic("chk_test_errors", details=1000, log=path, arg=test)
                terminal = bindings.get((path, test)) if verified else None
                if terminal and terminal[0] != observed.digest:
                    terminal = None
                failures.append({**entry, "marked_unknown": not entry["known"] and day == most_recent and not alphabetical,
                                 "regression": bool(previous and (
                                     str(previous["status"][0]) == "0"
                                     or (not alphabetical and prior_types.get(test) != entry["type"])
                                 )),
                                 "detail": detail,
                                 "terminal": terminal_link(terminal[1]) if terminal else None})
            has_failures |= bool(failures)
            previous_params = {"prev_day": previous_day, "prev_log": previous["log"]} if previous else {}
            cells.append({"status": status, "stale": stale, "failures": sort_failures(failures, filters["sortresby"])[:filters["limit"] + 1],
                          "visible_total": len(failures), "unknown_count": max(0, observed.counts[0] - known_count),
                          "known_count": known_count, "passed": observed.passed, "total": observed.counts[1],
                          "stamp": observed.stamp if filters["old_log"] else "",
                          "log": (artifact("log", path) or classic("get-log-file", log=path))
                          if status != "setup" or filters["show_setup"] else None,
                          "update": (editor(bucket=bucket_id(schedule, row), day=day) if editable else
                                     classic("update_known_failures", **opts, **previous_params, day=day, log=path))
                          if exact_log and not stale and observed.counts[0] else None,
                          "reruns": [{"label": Path(rerun).name, "href": artifact("rerun", rerun, path, observed.digest) or classic("get-log-file", log=rerun)}
                                     for rerun in cell["reruns"]] if filters["show_rerun"] and exact_log else []})
        if filters["suppress_no_fails"] and not has_failures and not (filters["only_known_failures"] and known):
            suppressed += 1
            continue
        params = {"file": row["options"]}
        if "/" not in row["tag"]:
            params["view"] = row["tag"]
        rows.append({"id": index, "options": Path(row["options"]).name, "tag": row["tag"], "keywords": bucket["keywords"],
                     "option_href": artifact("options", row["options"]) or classic("get-options-file", **params), "color_class": f"classic-{name}-{index}",
                     "known": known[:filters["limit"]], "known_total": len(known),
                     "known_update": (editor(bucket=bucket_id(schedule, row)) if editable else classic("update_known_failures", **opts))
                     if known else None, "cells": cells})
    return {"title": schedule["title"], "columns": columns, "rows": rows, "filters": filters,
            "filtered": filtered, "suppressed": suppressed,
            "links": {"schedule": "/classic-schedule?" + urlencode({"schedule": name, "old_log": int(filters["old_log"])}),
                      "classic": classic("show-failures", sched=schedule_path),
                      "known_cache": artifact("known-cache") or classic("get-options-file", day="known_failures", file=failure_cache("known_failures"),
                                             sched=schedule_path),
                      "known_edit": editor(day=first_day) if editable else classic(
                          "update_all_known_failures", day=first_day, file=failure_cache("known_failures"), sched=schedule_path),
                      "known_import": editor(mode="import") if editable else classic(
                          "show-failures", sched=schedule_path, import_known_failures=1),
                      "registry": "/registries#results"},
            "as_of": datetime.fromtimestamp(now).astimezone().isoformat()}


class ClassicFailures:
    def __init__(self, registrations, catalog, schedules, checkout, link_origin=None):
        self.link_origin = link_origin or schedules.classic_url
        self.paths = {}
        self.editor = None
        self.refresher = None
        self.details = None
        self.files = None
        self.schedules = schedules
        self.catalog = self.outside(catalog, checkout) if catalog else None
        for registration in registrations:
            name, separator, path = registration.partition("=")
            if not separator or not NAME.fullmatch(name) or name not in schedules.schedules or name in self.paths:
                raise ValueError("Register a matching schedule with --classic-failures NAME=/absolute/path/to/export.json")
            self.paths[name] = self.outside(path, checkout)
            load_snapshot(self.paths[name], schedules.schedules[name])
        if self.catalog:
            load_links(self.catalog, self.link_origin)

    def snapshot(self, name):
        if self.refresher and name in self.refresher.names:
            return self.refresher.current(name)[1]
        return read_snapshot(self.paths[name], self.schedules.schedules[name])

    def bindings(self):
        try:
            return load_links(self.catalog, self.link_origin) if self.catalog else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def outside(path, checkout):
        result = Path(absolute(str(path))).resolve(strict=True)
        if checkout in result.parents:
            raise ValueError("Keep Classic failure and link exports outside the source checkout")
        return result

    def resolve(self, path, query):
        if path == "/v1/classic-failures":
            return Route(read=lambda: {"schedules": [{"id": name, "title": self.schedules.schedules[name]["title"]}
                                                     | ({"baseline_promotions": True}
                                                        if self.details and self.details.batch_promotion_enabled(name) else {})
                                                     for name in self.paths]})
        match = re.fullmatch(r"/v1/classic-failures/([a-zA-Z0-9_-]{1,64})(/groups)?", path)
        if not match or match[1] not in self.paths:
            return None
        name, groups = match.groups()
        schedule = self.schedules.schedules[name]

        def read():
            data = self.snapshot(name)
            refreshable = self.refresher and name in self.refresher.names
            revision = self.refresher.revision(data) if refreshable else None
            editable = self.editor is not None and name in self.editor.paths
            if editable:
                self.editor.overlay(name, data)
            filters = read_filters(query, {**schedule["defaults"], "known_failures": data["known_failures"]})
            if groups:
                result = grouped_known(schedule, data, filters)
                return group_report(result) if filters["ascii"] else result
            bindings = self.bindings()
            if filters["ascii"]:
                filters.update(known_failures=True, only_known_failures=True)
            result = page_data(name, schedule, data, filters, self.schedules.classic_url, bindings, int(time()), editable,
                               self.details.href if self.details else None, self.files.href if self.files else None,
                               refreshable=refreshable)
            if refreshable:
                result["refresh_revision"] = revision
                active = {day for bucket in data["buckets"] for day in bucket["days"]}
                for column in result["columns"]:
                    column["can_refresh"] = column["day"] in active
            if editable:
                # Do not send an operator back to a second writer for a migrated report.
                result["links"]["classic"] = None
            if filters["ascii"]:
                lines = [line for row in result["rows"] for line in [
                    f'{row["options"]}, {row["tag"]}',
                    *(f'    {item["code"] or ""} --- {item["test"]} --- {item["comment"]}' for item in row["known"]),
                ]]
                return Payload(("\n".join(lines) + "\n").encode(), "text/plain; charset=utf-8")
            return result

        return Route(read=read)
