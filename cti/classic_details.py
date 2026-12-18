"""Capture and serve read-only Classic failure details by log and test identity."""

import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
from tarfile import TarError
import re
from urllib.parse import quote, urlencode

from lib.cti_artifacts import read_artifact_bytes
from tools.cti_session.dashboard import link as terminal_link

from .api import APIError, Payload, Route
from .classic_failures import load_snapshot, valid_digest
from .classic_schedules import DAYS, NAME, absolute, load, read_log, summary_failures
from .ingest import BINARY_LIMIT
from .native_catalog import NATIVE_OPTIONS, require_runnable, retained_plan
from .records import StoreError, identity
from .snapshots import archive_entries, file_bytes, read_regular
from .store import atomic_write

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "opencti.classic-case-details/v1"
ARTIFACT_LIMIT = 16 * 1024 * 1024
PREVIEW_LIMIT = 128 * 1024
PREVIEW_LINES = 1000
MANIFEST_LIMIT = 512 * 1024
EXTENSIONS = ("list", "z", "cm", "cpp", "gr", "r0", "gm", "gc", "rd")
SPECIAL_FILES = {"real_hardware.out", "time.out", "compare.results"}
HOOK_COMMAND = re.compile(
    rb'^(?:CTI_HOOK_STATUS_FILE="\$hook_status_file" )?(?:\$CTI_TIME_COMMAND )?'
    rb'(?:\$LIMIT [^\r\n]*? )?\./(\.cti-hook-[A-Za-z0-9_]{8}\.sh)(?: > "\$COLLECT_TMP" 2>&1)?\r?$',
    re.MULTILINE,
)
STATUSES = {"saved", "missing", "outside_roots", "unreadable", "too_large", "core_excluded"}
COMPARISON_FAILURES = {
    "OUTPUT DIFFERENCE FAILURES": ("DiffPgmOut", "out"),
    "COMPILER or LINKER DIFFERENCE FAILURES": ("DiagnosticMismatch", "err"),
}


def case_id(log, digest, test):
    return sha256(json.dumps([log, digest, test], ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def action_link(detail, action, attempt):
    """Review a pinned case and attempt, even if the operator later rebinds it."""
    return detail + "&" + urlencode({"live": 1, "review": action, "attempt": attempt})


def log_header(text):
    header = {}
    for line in text.splitlines():
        if line.startswith(("# END OF HEADER", "# http://", "http://", "# https://", "https://")):
            break
        if match := re.match(r"^(?:# )?(\S+?)\s*-->\s*(.*)$", line):
            header[match[1]] = match[2].rstrip()
    return header


def child_parts(value):
    parts = value.split("/")
    if any(part in {"", ".", ".."} or any(ord(char) < 32 for char in part) for part in parts):
        raise ValueError("Invalid relative Classic test name")
    return parts


def within(path, roots):
    return any(path == root or root in path.parents for root in roots)


def core_path(path, stem):
    name = path.name.casefold()
    return (name == "core" or name.endswith(".core") or name == "core." + stem.casefold()
            or bool(re.fullmatch(r"core\.[0-9]+", name)))


def core_image(raw):
    # Detect renamed ELF ET_CORE and 32/64-bit Mach-O MH_CORE files too.
    if raw.startswith(b"\x7fELF") and len(raw) >= 18:
        return (raw[5], raw[16:18]) in ((1, b"\x04\x00"), (2, b"\x00\x04"))
    if raw[:4] in (b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return raw[12:16] == b"\x04\x00\x00\x00"
    if raw[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf"):
        return raw[12:16] == b"\x00\x00\x00\x04"
    return False


def read_rooted(path, roots, limit=ARTIFACT_LIMIT, *, stem=""):
    """Read ordinary evidence. Only core_artifacts may admit process memory."""
    if not path.is_absolute():
        return "outside_roots", None
    try:
        resolved = path.resolve(strict=True)
        if not within(resolved, roots):
            return "outside_roots", None
        if core_path(path, stem) or core_path(resolved, stem):
            return "core_excluded", None
        # Source/master links may cross approved roots. Reopen the checked
        # target without following another link, including in parent folders.
        data, _ = read_artifact_bytes(resolved, roots, limit=limit)
        if core_image(data):
            return "core_excluded", None
        return "saved", data
    except FileNotFoundError:
        return "missing", None
    except OverflowError:
        return "too_large", None
    except (OSError, ValueError, RuntimeError):
        return "unreadable", None


def read_settings(path, roots, *keys):
    _, content = read_rooted(path, roots, PREVIEW_LIMIT)
    if content is None:
        return {}
    # TMEnv and per-test .env are executable shell files. Read literal assignments only.
    settings = {}
    for line in content.decode("utf-8", errors="replace").splitlines():
        if match := re.fullmatch(r'\s*export (\w+)=(.*)', line):
            if match[1] in keys:
                settings[match[1]] = match[2].strip('"\'')
    return settings


def case_layout(work, test, work_roots):
    parts = child_parts(test)
    candidate = work.joinpath(*parts)
    directory = candidate if candidate.is_dir() else candidate.parent
    resolved = directory.resolve()
    if not within(resolved, work_roots):
        raise ValueError("Resolved test directory is outside the configured work roots")
    config = read_settings(work / "TMEnv", work_roots, "EXT_TO_FE")
    extra = re.findall(r"(?:^|\s)(\w+):", config.get("EXT_TO_FE", ""))
    extensions = tuple(dict.fromkeys((*EXTENSIONS, *extra)))
    stem, dot, suffix = parts[-1].rpartition(".")
    return resolved, stem if dot and suffix in extensions else parts[-1], extensions


def working_file(file, stem, err, out):
    if file in SPECIAL_FILES or file == stem + ".remote_run":
        return True
    return file.startswith(stem + ".") and file.endswith(
        (err, out, ".sh", "result", "env", err + ".pbo", "diff", "out", "log", ".file")
    )


def master_suffixes(directory, stem, roots):
    settings = read_settings(directory / (stem + ".env"), roots, "ERROR_MASTER_SUFFIX", "OUTPUT_MASTER_SUFFIX")
    return {"err": settings.get("ERROR_MASTER_SUFFIX") or "err",
            "out": settings.get("OUTPUT_MASTER_SUFFIX") or "out"}


def inventory(directory, stem, extensions, roots, *, suffixes=None):
    suffixes = suffixes or master_suffixes(directory, stem, roots)
    err, out = suffixes["err"], suffixes["out"]
    working, sources = [], []
    if not directory.is_dir():
        return working, sources
    # Keep the historical .out.master alias visible alongside a custom output link.
    linked_sources = {stem + "." + suffix for suffix in (*extensions, err + ".master", out + ".master", "out.master")}
    windows_links = {stem + "." + suffix + ".lnk" for suffix in extensions}
    for path in sorted(directory.iterdir()):
        name = path.name
        linked = path.is_symlink()
        if working_file(name, stem, err, out) and (linked or path.is_file()):
            working.append(path)
        if linked and (name in linked_sources or (name.startswith(stem) and name.endswith(".sh"))):
            sources.append(path)
        elif name in windows_links and path.is_file():
            sources.append(path)
    return working, sources


def core_files(directory, stem):
    archive_name = re.compile(r"\..+\.run\.[A-Za-z0-9]{6}")
    case_archive = re.compile(rf"\.{re.escape(stem)}\.run\.[A-Za-z0-9]{{6}}")
    legacy_names = {"core", stem + ".core", "core." + stem}
    hits, visited = [], 0
    for parent, directories, files in os.walk(directory, followlinks=False):
        relative = Path(parent).relative_to(directory)
        parts = relative.parts
        if not parts:
            # Only enter this case's runtime archives.
            directories[:] = [
                name for name in directories if not archive_name.fullmatch(name) or case_archive.fullmatch(name)
            ]
        directories.sort()
        visited += 1 + len(directories) + len(files)
        if parts and case_archive.fullmatch(parts[0]):
            if len(parts) == 1:
                directories[:] = [name for name in directories if name == "cores"]
            else:
                directories.clear()
                for filename in sorted(files):
                    path = Path(parent) / filename
                    if re.fullmatch(r"core(?:\.[0-9]+)?", filename) and not path.is_symlink() and path.is_file():
                        hits.append((relative / filename).as_posix())
        else:
            hits.extend((relative / name).as_posix() for name in sorted(files) if name in legacy_names)
        if visited > 10000:
            return hits, True
    return hits, False


@contextmanager
def lock_pack(path):
    descriptor = os.open(path / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def content(pack, path, role, state, data):
    item = {"name": path.name, "role": role, "status": state, "object": None, "size": 0}
    if data is not None:
        digest = sha256(data).hexdigest()
        target = pack / "objects" / digest
        try:
            old = read_regular(target, ARTIFACT_LIMIT)
        except FileNotFoundError:
            atomic_write(target, data, mode=0o600)
        else:
            if sha256(old).hexdigest() != digest:
                raise ValueError("A previously stored Classic details object is corrupt")
        item.update(object=digest, size=len(data))
    return item


def core_artifacts(pack, directory, stem, cores, application):
    """Never infer ownership of a bare core in a shared unit directory."""
    for name in cores:
        if (not application and name not in {stem + ".core", "core." + stem}
                and not re.fullmatch(rf"\.{re.escape(stem)}\.run\.[A-Za-z0-9]{{6}}/cores/core(?:\.[0-9]+)?", name)):
            continue
        path = directory / name
        try:
            raw, _ = read_artifact_bytes(path, (directory,), limit=ARTIFACT_LIMIT)
            state = "saved"
        except OverflowError:
            state, raw = "too_large", None
        except OSError:
            state, raw = "unreadable", None
        yield {**content(pack, path, "core", state, raw), "name": name}


def capture_case(pack, schedule, path, digest, raw, case, work_roots, source_roots, include_cores=False):
    test = case["test"]
    header = log_header(raw.decode("utf-8", errors="replace"))
    if core_image(raw) or core_path(Path(path), Path(test).stem):
        raise ValueError("A core file cannot serve as the summary log")
    artifacts = [content(pack, Path(path), "summary", "saved", raw)]
    all_roots = work_roots + source_roots
    options = header.get("OPTIONS_FILE", "")
    stem = Path(test).stem
    work = Path(header.get("TEST_WORK_DIR", ""))
    directory = work
    host, cores, core_limit, notice = "", [], False, ""
    working, sources = [], []
    artifact_reads = {}
    try:
        if work.is_absolute() and within(work.resolve(), work_roots):
            directory, stem, extensions = case_layout(work, test, work_roots)
            if directory.is_dir():
                working, sources = inventory(directory, stem, extensions, all_roots)
                recipe = directory / (stem + ".sh")
                if recipe in working:
                    # Use the same bytes to discover hook references and save the recipe.
                    artifact_reads[recipe] = read_rooted(recipe, all_roots, stem=stem)
                    _, script = artifact_reads[recipe]
                    if script is not None:
                        index = working.index(recipe) + 1
                        hooks = (directory / name.decode("ascii") for name in sorted(set(HOOK_COMMAND.findall(script))))
                        working[index:index] = [hook for hook in hooks if not hook.is_symlink()]
                cores, core_limit = core_files(directory, stem)
            else:
                notice = "The original test directory is unavailable."
        else:
            notice = "The work directory is missing or outside the configured work roots."
    except (OSError, RuntimeError, ValueError):
        notice = "The test directory could not be read within the configured roots."
    for value in dict.fromkeys((options, header.get("OPTIONSFILE2"))):
        if value:
            option_path = Path(value)
            artifacts.append(content(pack, option_path, "options", *read_rooted(option_path, all_roots, stem=stem)))
    if len(working) + len(sources) > 512:
        notice = "Only the first 512 matching artifacts were retained."
    for role, files in (("working", working[:512]), ("source", sources[:max(0, 512 - len(working))])):
        for artifact in files:
            saved_read = artifact_reads.get(artifact)
            status, data = saved_read if saved_read is not None else read_rooted(artifact, all_roots, stem=stem)
            artifacts.append(content(pack, artifact, role, status, data))
            if status == "saved" and artifact.name in {stem + ".compile.sh", stem + ".iter_1.compile.sh"}:
                match = re.search(rb"# hostinfo: (\S+)", data)
                if match and (not host or artifact.name == stem + ".compile.sh"):
                    host = match[1].decode("utf-8", errors="replace")
    if include_cores and cores:
        application = directory == work.joinpath(*child_parts(test)).resolve()
        for count, item in enumerate(core_artifacts(pack, directory, stem, cores, application), 1):
            artifacts.append(item)
            if count == 16:
                core_limit = True
                break
    return {"schema": SCHEMA, "schedule": schedule["schedule"], "log": path, "log_sha256": digest,
            "test": test, "type": case["type"], "diagnostic": case["message"], "view": header.get("VIEW", ""),
            "options": options, "work_dir": str(directory), "host": host, "cores": cores, "core_limit": core_limit,
            "notice": notice, "artifacts": artifacts}


def export_cases(schedule_path, failure_path, output, work_roots, source_roots, days=(), tests=(), *, include_cores=False):
    schedule = load(schedule_path)
    snapshot = load_snapshot(failure_path, schedule)
    work_roots = tuple(Path(root).resolve(strict=True) for root in work_roots)
    source_roots = tuple(Path(root).resolve(strict=True) for root in source_roots)
    output = output.resolve()
    if within(output, (ROOT, *work_roots, *source_roots)) or any(within(root, (output,)) for root in (*work_roots, *source_roots)):
        raise ValueError("Keep the Classic details archive separate from the checkout and evidence roots")
    if not all(root.is_dir() and root != Path(root.anchor) for root in (*work_roots, *source_roots)):
        raise ValueError("Provide specific work and source directories")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("cases", "objects"):
        folder = output / name
        folder.mkdir(exist_ok=True, mode=0o700)
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Use real directories for Classic details archive data")

    counts = {"captured": 0, "already_captured": 0, "stale_or_missing": 0}
    seen = set()
    with lock_pack(output):
        for bucket in snapshot["buckets"]:
            for day, cell in bucket["cells"].items():
                if days and day not in days:
                    continue
                cases = [case for case in cell["failures"] if not tests or case["test"] in tests]
                if not cases:
                    continue
                path, digest = cell["log"], cell["sha256"]
                try:
                    raw = read_regular(path, ARTIFACT_LIMIT)
                    verified = digest == sha256(raw).hexdigest()
                    live = summary_failures(raw.decode("utf-8", errors="replace")) if verified else {}
                except (OSError, ValueError):
                    live = {}
                for case in cases:
                    identifier = case_id(path, digest, case["test"])
                    if identifier in seen:
                        continue
                    seen.add(identifier)
                    if live.get(case["test"]) != case["type"]:
                        counts["stale_or_missing"] += 1
                        continue
                    target = output / "cases" / (identifier + ".json")
                    if target.exists():
                        counts["already_captured"] += 1
                        continue
                    captured = capture_case(output, schedule, path, digest, raw, case, work_roots, source_roots, include_cores)
                    try:
                        unchanged = raw == read_regular(path, ARTIFACT_LIMIT)
                    except (OSError, ValueError):
                        unchanged = False
                    if not unchanged:
                        counts["stale_or_missing"] += 1
                        continue
                    manifest = json.dumps(captured, ensure_ascii=True, sort_keys=True).encode()
                    if len(manifest) > MANIFEST_LIMIT:
                        raise ValueError("The Classic case manifest exceeds its size limit")
                    atomic_write(target, manifest, mode=0o600)
                    counts["captured"] += 1
    return counts


def manifest_for(pack, identifier, schedule):
    record = json.loads(read_regular(pack / "cases" / (identifier + ".json"), MANIFEST_LIMIT))
    fields = {"schema", "schedule", "log", "log_sha256", "test", "type", "diagnostic", "view", "options",
              "work_dir", "host", "cores", "core_limit", "notice", "artifacts"}
    if (not isinstance(record, dict) or set(record) != fields or record["schema"] != SCHEMA
            or record["schedule"] != schedule["schedule"] or not valid_digest(record["log_sha256"])
            or any(not isinstance(record[key], str) for key in fields - {"cores", "core_limit", "artifacts"})
            or case_id(record["log"], record["log_sha256"], record["test"]) != identifier
            or not isinstance(record["cores"], list) or any(not isinstance(name, str) for name in record["cores"])
            or type(record["core_limit"]) is not bool or not isinstance(record["artifacts"], list)):
        raise ValueError("Invalid Classic case manifest")
    if not any(record["log"] in row["logs"].values() for row in schedule["rows"]):
        raise ValueError("Classic case log is outside the registered schedule")
    for item in record["artifacts"]:
        if (not isinstance(item, dict) or set(item) != {"name", "role", "status", "object", "size"}
                or not isinstance(item["name"], str) or not child_parts(item["name"])
                or item["role"] not in ("summary", "options", "working", "source", "core")
                or (item["name"] not in record["cores"] if item["role"] == "core" else "/" in item["name"])
                or not isinstance(item["status"], str) or item["status"] not in STATUSES or type(item["size"]) is not int
                or not 0 <= item["size"] <= ARTIFACT_LIMIT
                or (not valid_digest(item["object"]) if item["status"] == "saved" else item["object"] is not None)):
            raise ValueError("Invalid Classic artifact reference")
    if (not record["artifacts"] or record["artifacts"][0]["role"] != "summary"
            or record["artifacts"][0]["object"] != record["log_sha256"]):
        raise ValueError("The Classic case lacks its pinned summary log")
    return record


def preview(raw):
    if b"\0" in raw[:PREVIEW_LIMIT]:
        return {"binary": True, "head": "", "tail": "", "truncated": False}
    if len(raw) > PREVIEW_LIMIT:
        half = PREVIEW_LIMIT // 2
        return {"binary": False, "head": raw[:half].decode("utf-8", errors="replace"),
                "tail": raw[-half:].decode("utf-8", errors="replace"), "truncated": True}
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    if len(lines) <= PREVIEW_LINES:
        return {"binary": False, "head": text, "tail": "", "truncated": False}
    half = PREVIEW_LINES // 2
    return {"binary": False, "head": "".join(lines[:half]), "tail": "".join(lines[-half:]), "truncated": True}


def artifact_bytes(pack, item):
    raw = read_regular(pack / "objects" / item["object"], ARTIFACT_LIMIT)
    if len(raw) != item["size"] or sha256(raw).hexdigest() != item["object"]:
        raise ValueError("Classic artifact digest mismatch")
    return raw


def saved_source(pack, record, name):
    items = [item for item in record["artifacts"]
             if item["role"] == "source" and item["name"] == name and item["status"] == "saved"]
    if len(items) != 1:
        raise ValueError("Expected one saved Classic source or master")
    return artifact_bytes(pack, items[0])


class ClassicReruns:
    def __init__(self, registrations, paths, store):
        self.attempts = {}
        self.store = store
        for spec in registrations:
            parts = spec.split("=")
            if (len(parts) != 3 or parts[0] not in paths or not valid_digest(parts[1])
                    or not valid_digest(parts[2]) or tuple(parts[:2]) in self.attempts):
                raise ValueError("Use --classic-rerun NAME=CASE_ID=ATTEMPT_ID for a registered details archive.")
            name, case, attempt = parts
            self.attempts[name, case] = attempt

    def verify(self, pack, record, native, rows=None):
        # The saved case, not the live weekday slot, supplies identity and originals.
        log = artifact_bytes(pack, record["artifacts"][0]).decode("utf-8", errors="replace")
        test_id = record["test"]
        comparison = COMPARISON_FAILURES.get(record["type"])
        if comparison is None or summary_failures(log).get(test_id) != record["type"]:
            raise ValueError("Expected a saved comparison difference")
        tag, suffix = comparison
        if rows is None:
            rows = self.store.records()
        attempt = next((row for row in reversed(rows) if row["kind"] == "attempt"
                        and identity("attempt", row["key"]) == native), None)
        if (not attempt or attempt["key"][2] != test_id or attempt["data"].get("status") != "failed"
                or attempt["data"].get("raw_tag") != tag):
            raise ValueError("Expected a matching native comparison difference")
        saved = attempt["data"]
        plan = retained_plan(self.store, saved.get("native_plan_id"), rows)
        require_runnable(plan)
        test = next((test for test in plan["tests"] if test["id"] == test_id), None)
        replay = saved.get("native_replay", {})
        source_name = Path(test_id).name
        master_name = f"{Path(source_name).stem}.{suffix}.master"
        work_master = master_name if suffix == "err" else None
        if (not test or not isinstance(replay, dict) or plan.get("options_reader") != NATIVE_OPTIONS or plan.get("compile_profile")
                or test.get("driver", "regression") != "regression" or len(test.get("sources", ())) != 1
                or not valid_digest(replay.get("baseline_sha256")) or not replay.get("baseline_path")
                or replay.get("baseline_workfile") != work_master or replay.get("inputs_sha256") != plan["inputs_sha256"]):
            raise ValueError("Expected a native regression plan with a saved comparison master")
        source_path = test["sources"][0]["path"]
        original = self.store.read_object(plan["inputs_sha256"], max_bytes=BINARY_LIMIT)
        entries = archive_entries(original, allow_links=True)
        baseline = self.store.read_object(replay["baseline_sha256"], max_bytes=ARTIFACT_LIMIT)
        if (Path(source_path).name != source_name
                or saved_source(pack, record, source_name) != file_bytes(entries, source_path)
                or saved_source(pack, record, master_name) != baseline
                or file_bytes(entries, replay["baseline_path"]) != baseline):
            raise ValueError("The saved Classic source or master differs from the native inputs")
        return attempt, test, entries, baseline

    def view(self, name, case, pack, record):
        attempt = self.attempts.get((name, case))
        if not attempt:
            return None
        try:
            row, _, _, _ = self.verify(pack, record, attempt)
            href = "/?" + urlencode({"run": identity("run", row["key"][:2])}) + "#attempt-" + attempt
            return {"href": href, "error": None, "attempt": attempt}
        except (ValueError, OSError, RecursionError, TarError, StoreError):
            return {"href": None, "error": "The linked native attempt or matching saved source and master could not be verified."}


class ClassicDetails:
    def __init__(self, registrations, failures, checkout):
        self.paths = {}
        self.failures = failures
        self.reruns = None
        self.promotion = None
        for spec in registrations:
            name, separator, value = spec.partition("=")
            if not separator or not NAME.fullmatch(name) or name not in failures.paths or name in self.paths:
                raise ValueError("Register Classic details with NAME=/absolute/archive for a registered Classic failure view")
            pack = Path(absolute(value)).resolve(strict=True)
            if within(pack, (checkout,)) or not pack.is_dir():
                raise ValueError("Use a private Classic details archive outside the checkout")
            for directory in ("cases", "objects"):
                if (pack / directory).is_symlink() or not (pack / directory).is_dir():
                    raise ValueError("Expected a Classic details archive with cases and object directories")
            self.paths[name] = pack

    def href(self, name, log, digest, test):
        pack = self.paths.get(name)
        if pack is not None:
            identifier = case_id(log, digest, test)
            if (pack / "cases" / (identifier + ".json")).is_file():
                return "/classic-failure-details?" + urlencode({"schedule": name, "case": identifier})
        return None

    def batch_promotion_enabled(self, name):
        return bool(self.promotion and sum(schedule == name for schedule, _ in self.reruns.attempts) >= 2)

    def captured_case(self, name, identifier):
        schedule = self.failures.schedules.schedules[name]
        try:
            return manifest_for(self.paths[name], identifier, schedule)
        except FileNotFoundError as exc:
            raise APIError(404, "classic_case_not_found", "This Classic case was not captured in the registered archive.") from exc
        except (OSError, ValueError, RecursionError) as exc:
            raise APIError(503, "classic_case_unavailable", "The Classic case archive could not be verified.") from exc

    def resolve(self, path, query):
        batch = re.fullmatch(r"/v1/classic-details/([a-zA-Z0-9_-]{1,64})/baseline-promotions", path)
        if batch and self.promotion and batch[1] in self.paths:
            if query:
                raise APIError(400, "invalid_classic_details_request",
                               "This route accepts only a registered schedule identifier.")
            name = batch[1]
            pack = self.paths[name]
            schedule = self.failures.schedules.schedules[name]
            return Route(read=lambda: self.promotion.candidates(name, pack, schedule),
                         write=lambda request: self.promotion.preview_batch(
                             name, pack, lambda identifier: self.captured_case(name, identifier), request),
                         json_body=True)
        match = re.fullmatch(r"/v1/classic-details/([a-zA-Z0-9_-]{1,64})/([0-9a-f]{64})"
                             r"(?:/artifacts/([0-9]{1,3})(/download)?|(/baseline-promotion))?", path)
        if not match or match[1] not in self.paths:
            return None
        name, identifier, index, download, promote = match.groups()
        review = re.fullmatch(r"live=1&review=(rerun|remaster)&attempt=([0-9a-f]{64})", query or "")
        if query and ((query != "live=1" and not review) or index is not None or promote):
            raise APIError(400, "invalid_classic_details_request", "This route accepts only registered case and artifact identifiers.")
        pack = self.paths[name]

        if promote:
            if self.promotion is None:
                return None
            return Route(write=lambda request: self.promotion.preview(name, identifier, pack,
                                                                      self.captured_case(name, identifier), request),
                         json_body=True)

        def read():
            record = self.captured_case(name, identifier)
            if index is not None:
                return self.artifact(pack, record, int(index), bool(download))
            data = self.view(name, identifier, pack, record)
            if query and not data["current_log"]:
                raise APIError(409, "classic_case_stale", "The original log changed. Refresh the failure listing and link index.")
            if review and ((data["rerun"] or {}).get("attempt") != review[2]
                           or (review[1] == "remaster" and not data["baseline_promotion"])):
                raise APIError(409, "classic_review_unavailable",
                               "The linked attempt or review could not be verified. Check the saved evidence and dashboard settings.")
            return data

        return Route(read=read)

    @staticmethod
    def artifact(pack, record, index, download):
        items = record["artifacts"]
        if index >= len(items) or items[index]["status"] != "saved":
            raise APIError(404, "classic_artifact_missing", "This artifact was not saved.")
        item = items[index]
        try:
            data = artifact_bytes(pack, item)
        except (OSError, ValueError) as exc:
            raise APIError(503, "classic_artifact_unavailable", "The saved artifact is missing or fails its integrity check.") from exc
        if download:
            return Payload(data, "application/octet-stream", headers=(
                ("Content-Disposition", "attachment; filename*=UTF-8''" + quote(item["name"], safe="")),))
        return preview(data)

    def view(self, name, identifier, pack, record):
        legacy_url = self.failures.schedules.classic_url
        bindings = self.failures.bindings()
        expected = record["log_sha256"]
        log, test = record["log"], record["test"]
        saved = bindings.get((log, test))
        if saved and saved[0] == expected:
            try:
                summary = artifact_bytes(pack, record["artifacts"][0]).decode("utf-8", errors="replace")
                if summary_failures(summary).get(test) != record["type"]:
                    saved = None
            except (ValueError, OSError):
                saved = None
        current = read_log(log, identify=True).digest == expected
        classic = classic_log = None
        if current and legacy_url:
            base = legacy_url.rstrip("/") + "/cgi-bin/"
            classic = base + "chk_test_errors.cgi?" + urlencode({"log": log, "arg": test, "details": 1000})
            classic_log = base + "get-log-file.cgi?" + urlencode({"log": log})
        rerun = self.reruns.view(name, identifier, pack, record) if self.reruns else None
        changes = []
        for item in record["artifacts"]:
            if (item["role"] != "working" or not item["name"].endswith(".file") or item["status"] != "saved"
                    or item["size"] > 8192):
                continue
            try:
                note = artifact_bytes(pack, item).decode("utf-8", "replace").strip()
            except (OSError, ValueError):
                continue
            marker = re.fullmatch(r"([0-9]{1,6}):([^:\r\n]{1,4096})(?::[^\r\n]*)?", note)
            if marker:
                changes.append({"file": marker[2], "days": int(marker[1])})
        prefix = f"/v1/classic-details/{name}/{identifier}/artifacts/"
        record["artifacts"] = [{
            "name": item["name"], "role": item["role"], "status": item["status"], "size": item["size"],
            "sha256": item["object"],
            "preview": prefix + str(index) if item["status"] == "saved" else None,
            "download": prefix + str(index) + "/download" if item["status"] == "saved" else None,
        } for index, item in enumerate(record["artifacts"])]
        return {**record, "changes": changes, "current_log": current, "classic": classic, "classic_log": classic_log,
                "native_log": self.failures.files.href(name, "log", log) if current and self.failures.files else None,
                "terminal": terminal_link(saved[1]) if saved and saved[0] == expected else None,
                "rerun": rerun, "baseline_promotion": bool(self.promotion and rerun and rerun["href"]),
                "batch_promotion": self.batch_promotion_enabled(name),
                "back": "/classic-failures?" + urlencode({"schedule": name, "known_failures": 1})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", required=True, type=Path, help="exported Classic schedule JSON")
    parser.add_argument("--failures", required=True, type=Path, help="exported Classic failures JSON")
    parser.add_argument("--output", required=True, type=Path, help="private Classic details archive outside the checkout and evidence")
    parser.add_argument("--work-root", action="append", required=True, help="trusted Classic work directory root, repeatable")
    parser.add_argument("--source-root", action="append", default=[], help="additional trusted source or options root, repeatable")
    parser.add_argument("--day", action="append", default=[], choices=DAYS[:-1], help="capture only this weekday, repeatable")
    parser.add_argument("--test", action="append", default=[], help="capture only this exact test name, repeatable")
    parser.add_argument("--include-cores", action="store_true",
                        help="save bounded, case-specific core files in the private archive (may contain secrets)")
    args = parser.parse_args()
    try:
        counts = export_cases(args.schedule, args.failures, args.output, args.work_root, args.source_root, args.day, args.test,
                              include_cores=args.include_cores)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
