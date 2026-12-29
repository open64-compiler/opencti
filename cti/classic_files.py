"""Serve bounded, registered Classic logs, options and structured snapshots."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import parse_qs, quote, urlencode

from lib.cti_artifacts import MAX_BYTES, artifact_fd, option_lines, read_artifact_bytes
from tools.cti_session.dashboard import link as terminal_link

from .api import APIError, Payload, Route
from .classic_details import action_link, case_id, log_header, preview
from .classic_links import BUILD_FILES, file_key, file_link
from .classic_schedules import DAYS, absolute, iter_summary_failures, single_failure_summary, text as checked_text

VIRTUAL = {"schedule", "daily-cache", "known-cache"}
PAGE_SIZE = 100


def basic_filter(text, pattern):
    """Run Classic basic regular expressions as data with a bounded lifetime."""
    if any(char in pattern for char in "\n\r\0"):
        raise APIError(400, "invalid_filter", "Enter a single-line basic regular expression.")
    try:
        result = subprocess.run(["/usr/bin/grep", "-a", "-e", pattern], input=text.encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, env={"LC_ALL": "C"})
    except subprocess.TimeoutExpired as exc:
        raise APIError(400, "filter_timeout", "The expression took too long. Simplify the filter.") from exc
    except OSError as exc:
        raise APIError(503, "filter_unavailable", "Basic regular expressions require grep on the dashboard host.") from exc
    if result.returncode not in (0, 1):
        raise APIError(400, "invalid_filter", "Check the basic regular expression.")
    return result.stdout.decode("utf-8", errors="replace")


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
    unit: str = ""
    rerun_log: str = ""

    @property
    def key(self):
        return file_key(self.role, self.unit or self.path, self.parent, self.parent_digest)

    def companions(self):
        # The Classic launcher reserves a shared stem for .log, .opt and
        # .out. Other TM producers append .tmout to the summary filename.
        log = Path(self.path)
        if self.role == "rerun" and re.fullmatch(r"rerun\..+\.log", log.name):
            for role, path in (("options", log.with_suffix(".opt")), ("tmout", self.path + ".tmout"),
                               ("tmout", log.with_suffix(".out"))):
                yield File(role, str(path), self.parent, self.parent_digest, rerun_log=self.path)


class ClassicFiles:
    def __init__(self, directories, schedules, failures, triage_logs=(), builds=(), variables=(), extra_files=()):
        self.roots = roots(directories)
        self.schedules = schedules.schedules
        self.failures = failures
        self.variables = {}
        for setting in variables:
            key, sep, value = setting.partition("=")
            if not sep or key not in {"CTI_HOME", "CTI_GROUPS"} or key in self.variables:
                raise ValueError("Specify CTI_HOME or CTI_GROUPS once per --classic-option-var")
            self.variables[key] = absolute(value)
        self.builds = {name: {} for name in self.schedules}
        for spec in builds:
            name, _, pair = spec.partition("=")
            unit, sep, directory = pair.partition("=")
            if (not sep or name not in self.schedules or not checked_text(unit, 512)
                    or unit in self.builds[name]):
                raise ValueError("Use --classic-build NAME=UNIT=PATH with a unique unit per schedule")
            root = Path(absolute(directory))
            if not permitted(root / "report", self.roots):
                raise ValueError("Register build files below a --classic-artifact-root")
            self.builds[name][unit] = {role: File(role, str(root / filename), unit=unit)
                                       for role, filename in BUILD_FILES.items()}
        self.triage = self.registrations("triage", triage_logs, "--classic-triage-log")
        self.extra = self.registrations("file", extra_files, "--classic-file")

    def registrations(self, role, values, option):
        result = {name: {} for name in self.schedules}
        for registration in values:
            name, separator, value = registration.partition("=")
            if not separator or name not in self.schedules:
                raise ValueError(f"Use {option} NAME=PATH with a registered schedule")
            path = absolute(value)
            if not permitted(path, self.roots):
                raise ValueError(f"Register {role} files below a --classic-artifact-root")
            label = Path(path).name
            if label in result[name]:
                raise ValueError(f"Choose distinct filenames for {option} on each schedule")
            result[name][label] = File(role, path)
        return result

    def extra_links(self, name):
        return [{"label": label, "href": file_link(name, item.key)} for label, item in self.extra[name].items()]

    def triage_links(self, name):
        return [{"label": label, "href": self.href(name, item.role, item.path)}
                for label, item in self.triage[name].items()]

    def build_links(self, name):
        return [{"unit": unit, **{role: file_link(name, item.key) for role, item in pair.items()}}
                for unit, pair in self.builds[name].items()]

    def href(self, name, role, path="", parent="", parent_digest=""):
        if role in VIRTUAL or permitted(path, self.roots):
            key = File(role, path, parent, parent_digest).key
            return file_link(name, key)
        return None

    def registered(self, name):
        schedule = self.schedules[name]
        yield File("schedule", "")
        yield from self.triage[name].values()
        yield from self.extra[name].values()
        for pair in self.builds[name].values():
            yield from pair.values()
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
            data = self.failures.snapshot(name)
            aliases = set()
            for bucket in data["buckets"]:
                for cell in bucket["cells"].values():
                    if not cell["sha256"]:
                        continue
                    for path in cell["reruns"]:
                        rerun = File("rerun", path, cell["log"], cell["sha256"])
                        if rerun.key == key:
                            return rerun
                        # The regression driver only knows LOG at header creation.
                        # Resolve its ordinary log key to one registered parent.
                        if file_key("log", path) == key:
                            aliases.add(rerun)
                        for companion in rerun.companions():
                            if companion.key == key:
                                return companion
            if len(aliases) > 1:
                raise APIError(409, "classic_rerun_ambiguous", "Open this rerun from its original failure listing.")
            if aliases:
                return aliases.pop()
        raise APIError(404, "classic_file_not_registered", "No registered Classic artifact matches this link.")

    def read(self, name, item):
        schedule = self.schedules[name]
        if item.role == "schedule":
            return encode(schedule), "schedule.json", None
        if item.role in {"daily-cache", "known-cache"}:
            data = self.failures.snapshot(name)
            if self.failures.editor and name in self.failures.editor.paths:
                self.failures.editor.overlay(name, data)
            if item.role == "known-cache":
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
            if item.rerun_log:
                with artifact_fd(Path(item.rerun_log), self.roots) as (_, info):
                    if info.st_size > MAX_BYTES:
                        raise OverflowError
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

    def review_links(self, name, identifier, detail, single):
        details = self.failures.details
        if not detail or not details.reruns or not (attempt := details.reruns.attempts.get((name, identifier))):
            return {}
        links = {}
        try:
            # Only a single row can supersede a whole form. Verify its evidence
            # first. For a multi-case log, verify on click to bound page cost.
            if single:
                record = details.captured_case(name, identifier)
                pack = details.paths[name]
                if details.reruns.view(name, identifier, pack, record).get("attempt") != attempt:
                    return {}
            links["rerun_review"] = action_link(detail, "rerun", attempt)
            if details.promotion:
                if single:
                    details.promotion.candidate(name, identifier, pack, record, details.promotion.records())
                links["promotion_review"] = action_link(detail, "remaster", attempt)
        except APIError:
            pass  # Preserve any independently qualified action and the original form for the other.
        return links

    def log_links(self, name, item, raw, page):
        text = raw.decode("utf-8", errors="replace")
        header = log_header(text)
        options = header.get("OPTIONS_FILE")
        registered = {row["options"] for row in self.schedules[name]["rows"]}
        links = {"options": None, "tmout": None}
        candidates = item.companions() if item.role == "rerun" else [File("tmout", item.path + ".tmout")]
        for candidate in candidates:
            if links[candidate.role]:
                continue
            try:
                with artifact_fd(Path(candidate.path), self.roots) as (_, info):
                    if info.st_size <= MAX_BYTES:
                        links[candidate.role] = file_link(name, candidate.key)
            except OSError:
                continue
        if not links["options"] and options in registered:
            links["options"] = self.href(name, "options", options)
        digest = sha256(raw).hexdigest()
        base = self.failures.schedules.classic_url
        bindings = self.failures.bindings()
        messages = {}
        if name in self.failures.paths:
            try:
                snapshot = self.failures.snapshot(name)
            except APIError:
                snapshot = {"buckets": []}  # A broken cache must not hide the registered log.
            for bucket in snapshot["buckets"]:
                for cell in bucket["cells"].values():
                    if cell["log"] == item.path and cell["sha256"] == digest:
                        for failure in cell["failures"]:
                            messages[failure["test"], failure["type"]] = failure["message"][:4096]
        tests = []
        # Only retain one page, even when a large PASSES section comes first.
        lines = text.splitlines()
        start = page * PAGE_SIZE
        cases, count = [], 0
        for passed in (False, True):
            for test, result in iter_summary_failures(lines, include_passes=passed):
                if (result.lower() == "passes") != passed:
                    continue
                if start <= count < start + PAGE_SIZE:
                    cases.append((test, result))
                count += 1
        single = count == 1 and bool(cases) and single_failure_summary(lines) == cases[0]
        for test, result in cases:
            if result.lower() == "passes":
                tests.append({"test": test, "result": result, "passed": True})
                continue
            details = self.failures.details
            detail = details.href(name, item.path, digest, test) if details else None
            identifier = case_id(item.path, digest, test)
            saved = f"/v1/classic-details/{name}/{identifier}" if detail else None
            reviews = self.review_links(name, identifier, detail, single)
            if not detail and base:
                detail = base.rstrip("/") + "/cgi-bin/chk_test_errors.cgi?" + urlencode(
                    {"log": item.path, "arg": test, "details": 1000})
            binding = bindings.get((item.path, test))
            tests.append({"test": test, "result": result, "detail": detail, "saved": saved, **reviews,
                          "diagnostic": messages.get((test, result)),
                          "terminal": terminal_link(binding[1]) if binding and binding[0] == digest else None})
        # Only a single-case log has an unambiguous per-case replacement for the
        # whole form. Multi-case and pass selection still need the site controls.
        if base and item.role == "log" and self.schedules[name]["schema"] == "opencti.classic-schedule/v1":
            for action, handler, review in (("rerun", "rerun_test.cgi", "rerun_review"),
                                            ("remaster", "remaster-test.cgi", "promotion_review")):
                if not single or review not in tests[0]:
                    links[action] = base.rstrip("/") + "/cgi-bin/" + handler + "?" + urlencode({"log": item.path})
        return links, tests, count

    def resolve(self, path, query):
        match = re.fullmatch(r"/v1/classic-files/([a-zA-Z0-9_-]{1,64})/([0-9a-f]{64})(/download)?", path)
        if not match or match[1] not in self.schedules:
            return None
        try:
            params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=5) if query else {}
            if (params.keys() - {"lines", "find", "includes", "mode", "page"} or any(len(values) != 1 for values in params.values())
                    or (match[3] and params)):
                raise ValueError
            lines = params.get("lines", ["300"])[0]
            if lines != "all" and not re.fullmatch(r"[0-9]{1,7}", lines):
                raise ValueError
            mode = params.get("mode", ["literal"])[0]
            page = params.get("page", ["0"])[0]
            if mode not in ("literal", "basic") or not re.fullmatch(r"[0-9]{1,6}", page):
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
            endpoint = f"/v1/classic-files/{name}/{item.key}/download"
            if download:
                return Payload(data, "application/octet-stream", headers=(
                    ("Content-Disposition", "attachment; filename*=UTF-8''" + quote(label, safe="")),))
            links, tests, count = self.log_links(name, item, data, int(page)) if item.role in ("log", "rerun") else ({}, [], 0)
            if item.unit:
                links.update({role: file_link(name, other.key) for role, other in self.builds[name][item.unit].items()
                              if role != item.role})
            if b"\0" not in data:
                text = data.decode("utf-8", errors="replace")
                if item.role == "options" and includes == "1":
                    text = "".join(option_lines(Path(item.path), text, self.roots, self.variables.copy(), (Path(item.path),),
                                                [MAX_BYTES, 64], render=str))
                if mode == "basic" and needle:
                    text = basic_filter(text, needle)
                selected = text.splitlines(keepends=True)
                if mode == "literal" and needle:
                    selected = [line for line in selected if needle.casefold() in line.casefold()]
                tail_limited = lines != "all" and len(selected) > int(lines)
                data = b"" if lines != "all" and not int(lines) else "".join(
                    selected[-int(lines):] if tail_limited else selected).encode()
            else:
                tail_limited = False
            metadata = {"size": info.st_size, "mode": stat.filemode(info.st_mode),
                        "modified": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()} if info else None
            return {"name": label, "role": item.role, "download": endpoint, "preview": preview(data), "metadata": metadata,
                    "tail_limited": tail_limited, "links": links, "tests": tests, "test_count": count,
                    "page": int(page), "page_size": PAGE_SIZE}

        return Route(read=read)
