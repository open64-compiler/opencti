"""Serve bounded, registered Classic logs, options and structured snapshots."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from urllib.parse import parse_qs, quote, urlencode

from lib.cti_artifacts import MAX_BYTES, option_lines, read_artifact_bytes
from tools.cti_session.dashboard import link as terminal_link

from .api import APIError, Payload, Route
from .classic_details import log_header, preview
from .classic_failures import load_links, read_snapshot
from .classic_schedules import DAYS, absolute, summary_failures

VIRTUAL = {"schedule", "daily-cache", "known-cache"}


def roots(values):
    return tuple(Path(absolute(value)) for value in values)


def permitted(path, allowed):
    target = Path(path)
    return any(root in target.parents for root in allowed)


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=True, sort_keys=True) + "\n").encode()


@dataclass(frozen=True)
class File:
    role: str
    path: str
    parent: str = ""
    parent_digest: str = ""

    @property
    def key(self):
        return sha256(encode([self.role, self.path, self.parent, self.parent_digest])).hexdigest()


class ClassicFiles:
    def __init__(self, directories, schedules, failures, triage_logs=()):
        self.roots = roots(directories)
        self.schedules = schedules.schedules
        self.failures = failures
        self.triage = {name: {} for name in self.schedules}
        for registration in triage_logs:
            name, separator, value = registration.partition("=")
            if not separator or name not in self.schedules:
                raise ValueError("Use --classic-triage-log NAME=PATH with a registered schedule")
            path = absolute(value)
            if not permitted(path, self.roots):
                raise ValueError("Register triage logs below a --classic-artifact-root")
            label = Path(path).name
            if label in self.triage[name]:
                raise ValueError("Choose distinct triage log filenames for each schedule")
            self.triage[name][label] = File("triage", path)

    def triage_links(self, name):
        return [{"label": label, "href": self.href(name, item.role, item.path)}
                for label, item in self.triage[name].items()]

    def href(self, name, role, path="", parent="", parent_digest=""):
        if role in VIRTUAL or permitted(path, self.roots):
            key = File(role, path, parent, parent_digest).key
            return "/classic-file?" + urlencode({"schedule": name, "file": key})
        return None

    def registered(self, name):
        schedule = self.schedules[name]
        yield File("schedule", "")
        yield from self.triage[name].values()
        for row in schedule["rows"]:
            yield File("options", row["options"])
            for path in set(row["logs"].values()):
                yield File("log", path)
                yield File("tmout", path + ".tmout")
        if name in self.failures.paths:
            yield File("known-cache", "")
            for day in DAYS[:-1]:
                yield File("daily-cache", day)

    def entry(self, name, key):
        item = next((item for item in self.registered(name) if item.key == key), None)
        if item:
            return item
        if name in self.failures.paths:
            data = read_snapshot(self.failures.paths[name], self.schedules[name])
            for bucket in data["buckets"]:
                for cell in bucket["cells"].values():
                    if cell["sha256"]:
                        for path in cell["reruns"]:
                            item = File("rerun", path, cell["log"], cell["sha256"])
                            if item.key == key:
                                return item
        raise APIError(404, "classic_file_not_registered", "No registered Classic artifact matches this link.")

    def read(self, name, item):
        schedule = self.schedules[name]
        if item.role == "schedule":
            return encode(schedule), "schedule.json", None
        if item.role in {"daily-cache", "known-cache"}:
            data = read_snapshot(self.failures.paths[name], schedule)
            if item.role == "known-cache":
                if self.failures.editor and name in self.failures.editor.paths:
                    self.failures.editor.overlay(name, data)
                known = [{"options": bucket["options"], "view": bucket["view"], "known": bucket["known"]}
                         for bucket in data["buckets"]]
                return encode(known), "known-failures.json", None
            daily = [{"options": bucket["options"], "view": bucket["view"], **bucket["cells"][item.path]}
                     for bucket in data["buckets"]]
            return encode(daily), f"{item.path}-failures.json", None

        try:
            def check_parent():
                if item.parent:
                    summary, _ = read_artifact_bytes(Path(item.parent), self.roots)
                    if sha256(summary).hexdigest() != item.parent_digest:
                        raise APIError(409, "classic_rerun_stale", "The original log slot changed. Refresh the failure listing.")

            check_parent()
            path = Path(item.path)
            data, info = read_artifact_bytes(path, self.roots)
            check_parent()
            return data, path.name, info
        except FileNotFoundError as exc:
            raise APIError(404, "classic_file_missing", "The registered artifact is unavailable.") from exc
        except OverflowError as exc:
            raise APIError(413, "classic_file_too_large", "The registered artifact exceeds the 8 MiB limit.") from exc
        except OSError as exc:
            raise APIError(403, "classic_file_unavailable", "The registered artifact could not be read within its approved roots.") from exc

    def log_links(self, name, item, raw):
        options = log_header(raw.decode("utf-8", errors="replace")).get("OPTIONS_FILE")
        registered = {row["options"] for row in self.schedules[name]["rows"]}
        tmout = item.path + ".tmout"
        links = {"options": self.href(name, "options", options) if options in registered else None,
                 "tmout": self.href(name, "tmout", tmout) if permitted(tmout, self.roots) and Path(tmout).is_file() else None}
        digest = sha256(raw).hexdigest()
        base = self.failures.schedules.classic_url
        try:
            bindings = load_links(self.failures.catalog, base) if self.failures.catalog else {}
        except (OSError, ValueError):
            bindings = {}
        tests = []
        cases = summary_failures(raw.decode("utf-8", errors="replace"))
        for test, result in list(cases.items())[:300]:
            detail = self.failures.details.href(name, item.path, digest, test) if self.failures.details else None
            if not detail and base:
                detail = base.rstrip("/") + "/cgi-bin/chk_test_errors.cgi?" + urlencode(
                    {"log": item.path, "arg": test, "details": 1000})
            binding = bindings.get((item.path, test))
            tests.append({"test": test, "result": result, "detail": detail,
                          "terminal": terminal_link(binding[1]) if binding and binding[0] == digest else None})
        return links, tests, len(cases)

    def resolve(self, path, query):
        match = re.fullmatch(r"/v1/classic-files/([a-zA-Z0-9_-]{1,64})/([0-9a-f]{64})(/download)?", path)
        if not match or match[1] not in self.schedules:
            return None
        try:
            params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3) if query else {}
            if (params.keys() - {"lines", "find", "includes"} or any(len(values) != 1 for values in params.values())
                    or (match[3] and params)):
                raise ValueError
            lines = params.get("lines", ["300"])[0]
            if lines not in {"100", "300", "1000", "all"}:
                raise ValueError
            needle = params.get("find", [""])[0]
            includes = params.get("includes", ["0"])[0]
            if len(needle) > 256 or includes not in {"0", "1"}:
                raise ValueError
        except ValueError as exc:
            raise APIError(400, "invalid_classic_file_options", "Choose supported display options.") from exc
        name, key, download = match.groups()

        def read():
            item = self.entry(name, key)
            data, label, info = self.read(name, item)
            if len(data) > MAX_BYTES:
                raise APIError(413, "classic_file_too_large", "The registered artifact exceeds the 8 MiB limit.")
            endpoint = f"/v1/classic-files/{name}/{key}/download"
            if download:
                return Payload(data, "application/octet-stream", headers=(
                    ("Content-Disposition", "attachment; filename*=UTF-8''" + quote(label, safe="")),))
            links, tests, count = self.log_links(name, item, data) if item.role == "log" else ({}, [], 0)
            if b"\0" not in data:
                text = data.decode("utf-8", errors="replace")
                if item.role == "options" and includes == "1":
                    text = "".join(option_lines(Path(item.path), text, self.roots, {}, (Path(item.path),),
                                                [MAX_BYTES, 64], render=str))
                selected = [line for line in text.splitlines(keepends=True) if needle.casefold() in line.casefold()]
                tail_limited = lines != "all" and len(selected) > int(lines)
                data = "".join(selected[-int(lines):] if tail_limited else selected).encode()
            else:
                tail_limited = False
            metadata = {"size": info.st_size, "mode": stat.filemode(info.st_mode),
                        "modified": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()} if info else None
            return {"name": label, "role": item.role, "download": endpoint, "preview": preview(data), "metadata": metadata,
                    "tail_limited": tail_limited, "links": links, "tests": tests, "test_count": count}

        return Route(read=read)
