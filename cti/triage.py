"""Read a failed attempt's saved evidence without staging or executing a replay."""

import re
import shlex

from .records import SHA256, StoreError
from .store import ArtifactTooLarge, decode

PREVIEW = 32 * 1024
READ_LIMIT = 8 * 1024 * 1024


def _text(value):
    return value if isinstance(value, str) else ""


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


class _Evidence:
    """Only address artifacts by digest. No manifest path is a host filename."""

    def __init__(self, catalog, identifier):
        self.catalog = catalog
        self.truncated = False
        self.unavailable = set(catalog.unavailable_objects)
        manifest = catalog.manifests.get(identifier, {})
        self.files = {}
        if manifest.get("state") == "verified":
            self.files = {entry["path"]: entry["sha256"] for entry in manifest["entries"]
                          if self.link(entry.get("sha256"))}

    def link(self, digest):
        if (SHA256.fullmatch(_text(digest)) and digest in self.catalog.objects
                and digest not in self.unavailable):
            return digest
        return None

    def read(self, digest):
        if not SHA256.fullmatch(_text(digest)) or digest in self.unavailable:
            return None
        try:
            return self.catalog.store.read_object(digest, max_bytes=READ_LIMIT)
        except ArtifactTooLarge:
            self.truncated = True
        except StoreError:
            self.unavailable.add(digest)
        return None

    def metadata(self, digest):
        raw = self.read(digest)
        if raw:
            try:
                return _mapping(decode(raw))
            except StoreError:
                pass
        return {}

    def text(self, digest):
        raw = self.read(digest)
        if raw is None or re.search(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f\x7f]", raw):
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            # Replacement characters could hide a difference in binary data.
            return None

    def snippet(self, text, start=0, length=PREVIEW):
        if text is None:
            return None
        # Text was decoded strictly above. Only a final split UTF-8 character
        # can need dropping to keep the original preview byte budget.
        value = text[start:start + length].encode()[:PREVIEW].decode("utf-8", errors="ignore")
        if start or len(value) < len(text):
            self.truncated = True
        return value


def _compiler(run, recipe, plan, test):
    label = _text(run.get("compiler"))
    if label and not label.startswith(("Worker image · ", "sha256:")):
        return label
    case = next((row for row in _rows(plan.get("tests")) if row.get("id") == test), {})
    version = _mapping(_mapping(case.get("options")).get("COMPILER_VERSION")).get("value")
    if _text(version):
        return version
    env = _mapping(recipe.get("environment"))
    tools = [_text(env.get(key)) for key in ("CC", "CXX", "FC")]
    if not any(tools):
        compile_phase = next((row for row in _rows(recipe.get("phases")) if row.get("name") == "compile"), {})
        commands = compile_phase.get("argv")
        if (isinstance(commands, list) and commands and isinstance(commands[0], list)
                and commands[0] and compile_phase.get("compiler_phase")):
            tools = [_text(commands[0][0])]
    return (", ".join(dict.fromkeys(filter(None, tools))) + " · version not recorded") if any(tools) else ""


def _comparison(tag, recipe, phase, step, argv):
    """Name the two files consumed by the captured comparator, including filters."""
    mode = phase.get("mode")
    if mode == "diagnostic_baseline":
        baseline = _mapping(phase.get("diagnostic")).get("baseline")
        return _text(baseline), _text(step.get("stderr")), "Saved diagnostic baseline and compiler stderr"
    if tag == "DiffPgmOut":
        stem = _text(recipe.get("stem"))
        if mode == "marker" and phase.get("marker") == "compare.results":
            # The application hook copies the output here before calling diff.
            # SPECIN selects the input. An explicit SPECOUT selects the reference.
            settings = dict(arg.split("=", 1) for arg in argv if arg.startswith(("SPECIN=", "SPECOUT=")))
            dataset = settings.get("SPECOUT", settings.get("SPECIN", ""))
            if stem and re.fullmatch(r"[\w-]+", dataset):
                return (f"data/{dataset}/output/{stem}.out", f"run/00000001/{stem}.out",
                        " ".join(f"{key}={value}" for key, value in settings.items()))
        # DSL phases can also use exit_compare with arbitrary oracle arguments.
        # Only the regression adapter places a named output master here.
        master = stem + ".out.master"
        if mode == "filtered_compare" and len(argv) >= 3 and argv[-2] == master:
            return argv[-2], argv[-3], "Captured baseline and filtered program output"
        if mode in ("compare", "exit_compare") and len(argv) >= 2 and argv[-1] == master:
            return argv[-1], argv[-2], "Captured baseline and program output"
    return "", "", ""


def _first_mismatch(expected, actual):
    # Compare whole blocks before scanning the one with the first change.
    common = min(len(expected), len(actual))
    for start in range(0, common, PREVIEW):
        end = min(start + PREVIEW, common)
        if expected[start:end] != actual[start:end]:
            return next(i for i in range(start, end) if expected[i] != actual[i])
    return common


def _previews(evidence, expected_digest, actual_digest):
    expected = evidence.text(evidence.link(expected_digest))
    actual = evidence.text(evidence.link(actual_digest))
    line = column = None
    preview_line = preview_column = 1
    start, length = 0, PREVIEW
    if expected is not None and actual is not None and expected != actual:
        offset = _first_mismatch(expected, actual)
        row = expected.rfind("\n", 0, offset) + 1
        line = expected.count("\n", 0, offset) + 1
        column = offset - row + 1
        # The common prefix gives both snippets identical origins, including
        # when the change is a newline on one side and EOF on the other.
        if column > 64 or any(len(text) > offset + 80 and "\n" not in text[offset:offset + 80]
                              for text in (expected, actual)):
            start = max(row, offset - 40)
            preview_line = line
            preview_column = start - row + 1
            length = offset - start + 80
        elif offset > 1024:
            start, preview_line, length = row, line, 2048
            for _ in range(3):
                if not start:
                    break
                previous = expected.rfind("\n", 0, start - 1) + 1
                if start - previous > 160:
                    break
                start, preview_line = previous, preview_line - 1
    return {"expected": evidence.snippet(expected, start, length),
            "actual": evidence.snippet(actual, start, length),
            "first_difference": line, "first_column": column,
            "preview_line": preview_line, "preview_column": preview_column}


def describe(catalog, identifier):
    """Describe the recorded failure, even when the worker or replay is unavailable."""
    attempt = catalog.lookup("attempt", identifier)
    run = catalog.run_records[attempt["run_id"]]
    _, native, roles = catalog.portable.get(identifier, (None, {}, {}))
    evidence = _Evidence(catalog, identifier)
    files = evidence.files
    recipe = evidence.metadata(files.get("recipe.json"))
    observation = evidence.metadata(files.get("observation.json"))
    plan_digest = roles.get("plan.json")
    if not plan_digest and run.get("native_plan_id"):
        plan_digest = catalog.pins.get("native-plan:" + run["native_plan_id"], {}).get("sha256")
    plan = evidence.metadata(plan_digest)
    git = _mapping(plan.get("git_source"))

    # The worker stops at the first failing command. A recipe may also contain
    # later commands which were never executed.
    failed = next((row for row in _rows(observation.get("phases")) if row.get("disposition") == "failed"), {})
    phase = _text(failed.get("phase")) or next((
        row["phase"] for row in catalog.ordered["phase"]
        if row["attempt_id"] == identifier and row.get("outcome") == "failed"), "")
    spec = next((row for row in _rows(recipe.get("phases")) if row.get("name") == phase), {})
    steps = _rows(failed.get("steps"))
    step = steps[-1] if steps else {}
    argv = step.get("argv")
    if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
        argv = []
    command = shlex.join(argv)
    tag = attempt.get("raw_tag") or ""
    expected_name, actual_name, basis = _comparison(tag, recipe, spec, step, argv)
    baseline = catalog.baselines.get(attempt.get("baseline_id"), {})
    expected_digest = files.get(expected_name)
    if expected_name and spec.get("mode") != "marker":
        expected_digest = roles.get("expected.out") or baseline.get("sha256") or expected_digest
    actual_digest = files.get(actual_name)
    previews = _previews(evidence, expected_digest, actual_digest)

    marker = _text(spec.get("marker"))
    preferred = [marker, _text(step.get("stderr"))]
    if phase == "compare" and actual_name:
        preferred.append(argv[-1] if spec["mode"] == "filtered_compare" else actual_name + ".diff")
    preferred.append(_text(step.get("stdout")))
    diagnostic = _text(step.get("launch_error"))
    if not diagnostic:
        for name in preferred:
            diagnostic = evidence.snippet(evidence.text(files.get(name))) or ""
            if diagnostic.strip():
                break
    names = [name for name in files if name.endswith((".stderr", ".stdout", ".err", ".log", ".diff"))]
    logs = {name: files[name] for name in preferred if name in files}
    if expected_name:
        logs[expected_name] = expected_digest
    if actual_name:
        logs[actual_name] = actual_digest
    for name in sorted(names):
        logs.setdefault(name, files[name])
    if run.get("log_digest"):
        logs.setdefault("summary.log", run["log_digest"])
    return {
        "test": attempt["test"], "tag": tag, "run_id": attempt["run_id"], "phase": phase,
        "command_truncated": len(command) > PREVIEW,
        "command": command[:PREVIEW], "compiler": _compiler(run, recipe, plan, attempt["test"]),
        "revision": _text(git.get("revision")), "repository": _text(git.get("repository")),
        "image": _text(run.get("worker_image")) or _text(native.get("image_id")),
        "logs": [{"name": name, "sha256": digest} for name, digest in logs.items() if evidence.link(digest)],
        **previews, "expected_name": expected_name, "actual_name": actual_name,
        "expected_sha256": evidence.link(expected_digest), "actual_sha256": evidence.link(actual_digest),
        "comparison_basis": basis,
        "diagnostic": diagnostic[:PREVIEW],
        "truncated": evidence.truncated or len(command) > PREVIEW or len(diagnostic) > PREVIEW,
    }
