"""Build a reviewed Git adoption draft from a direct regression upload."""
import base64
from pathlib import PurePosixPath
import re

from .adoption import MAX_FILE, checked_path, conflict, git, git_file, invalid
from .adapters.regression_catalog import config_value, source_mapping, stem_of
from .native_catalog import OPEN64_DEFAULTS
from .store import sha256

FRONTENDS = source_mapping({"EXT_TO_FE": {"value": OPEN64_DEFAULTS["EXT_TO_FE"]}})
BOOLEANS = {"LINK_TESTS", "LINK_TESTS_EXE", "RUN_TESTS", "CT_NEG", "CT_DIFF", "CT_CHECK_EXIT", "OUTPUT_COMPARE",
            "RUN_TESTS_CHECK_EXIT", "RUN_TESTS_ECHO_EXIT", "RUN_TESTS_NEG", "RUN_TESTS_PAD_OUTPUT"}
COMPILER_FLAG = re.compile(
    r"-(?:O[0-4sg]|g[0-3]?|Wall|Wextra|Werror|Wpedantic|pedantic|pthread|std=[A-Za-z0-9+_-]+"
    r"|[DU][A-Za-z_]\w*(?:=[A-Za-z0-9_.+-]+)?|f(?:no-)?(?:inline|fast-math|unroll-loops|omit-frame-pointer"
    r"|strict-aliasing|diagnostics-show-caret|PIC)|fdiagnostics-color=never"
    r"|(?:OPT|LNO|WOPT|INLINE|CG):[A-Za-z0-9_:=+-]+)")
VALUES = {
    "OPT_LEVEL": r"(?:[0-4]|fast)", "TIME_LIMIT": r"[1-9][0-9]{0,5}", "OMP_NUM_THREADS": r"[1-9][0-9]{0,4}",
    "DATA_MODE": r"(?:-m(?:32|64)|\+DD(?:32|64))", "DATA_MODE_MAPPING": r"\+DD(?:32|64)/(?:-m(?:32|64))?",
    "OUTPUT_MASTER_SUFFIX": r"(?:out|txt|stdout|result|expected)",
    "RUNTIME_OUTPUT_QUALIFIERS": r"(?:OPT_LEVEL|DATA_MODE|OMP_NUM_THREADS)",
    "LIBS": r"-l[A-Za-z0-9_+.-]+", "RUN_OPTIONS": r"[A-Za-z0-9_.:=,+-]+", "RUN_STDIN_INPUT": r"[\w.+-]+",
    "TEST_AUXFILES": r"[\w.+-]+",
    **dict.fromkeys(("CC_OPTIONS", "CXX_OPTIONS", "FC_OPTIONS"), COMPILER_FLAG),
}
SINGLE = {"OPT_LEVEL", "TIME_LIMIT", "OMP_NUM_THREADS", "DATA_MODE", "OUTPUT_MASTER_SUFFIX", "RUN_STDIN_INPUT"}


def allowed_options(registry):
    return sorted({row["key"] for row in registry["entries"]} & (BOOLEANS | VALUES.keys()))


def uploads(files):
    if not isinstance(files, list) or len(files) > 32:
        invalid("Select at most 32 files.")
    result = {}
    for file in files:
        if not isinstance(file, dict) or set(file) != {"name", "content_base64"}:
            invalid("Each upload needs a filename and base64 contents.")
        name, data = file["name"], file["content_base64"]
        if len(checked_path(name).parts) != 1 or name.startswith("-") or name.endswith("."):
            invalid("Choose a filename without directories, leading dashes or trailing dots.")
        if name in result:
            invalid(f"Select {name} only once.")
        if not isinstance(data, str) or len(data) > 4 * ((MAX_FILE + 2) // 3):
            invalid(f"Upload at most 128 KiB for {name}.")
        try:
            result[name] = base64.b64decode(data, validate=True)
        except ValueError:
            invalid(f"Invalid base64 upload for {name}.")
        if len(result[name]) > MAX_FILE:
            invalid(f"Upload at most 128 KiB for {name}.")
    return result


def text(data, name):
    try:
        return data.decode()
    except UnicodeError:
        invalid(f"Use UTF-8 text for {name}.")


def settings(body, registry):
    allowed = allowed_options(registry)
    result = {}

    def add(key, value):
        if key not in allowed:
            invalid(f"{key} is unavailable for direct enrollment. Use a registered draft for site settings.")
        if not isinstance(value, str) or not value or len(value) > 1024:
            invalid(f"Enter a value for {key} up to 1024 characters.")
        if key in BOOLEANS:
            value = value.lower()
            if value not in ("true", "false"):
                invalid(f"Choose true or false for {key}.")
        else:
            words = [value] if key in SINGLE else value.split(" ")
            if any(not re.fullmatch(VALUES[key], word) for word in words):
                invalid(f"Unsupported value for {key}. Use a registered draft for custom options.")
        if result.setdefault(key, value) != value:
            invalid(f"Remove conflicting values for {key}.")

    if body.get("config") is not None:
        (name, raw), = uploads([body["config"]]).items()
        for number, line in enumerate(text(raw, name).splitlines(), 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                key, option = config_value(line, name)
            except ValueError:
                invalid(f"Use a literal NAME=value on line {number} of {name}.")
            add(key, option["value"])
    options = body.get("options", {})
    if not isinstance(options, dict):
        invalid("Supply options as name and value pairs.")
    for key, value in options.items():
        add(key, value)
    data = result.get("DATA_MODE", "")
    if data.startswith("+DD") and not any(item.startswith(data + "/") for item in result.get("DATA_MODE_MAPPING", "").split()):
        invalid("Provide a matching DATA_MODE_MAPPING for this DATA_MODE.")
    return result


def source_files(files):
    lists = [name for name in files if name.endswith(".list")]
    sources = [name for name in files if PurePosixPath(name).suffix[1:] in FRONTENDS]
    auxiliary = [name for name in files if name not in sources and name not in lists]
    if not sources or len(lists) > 1:
        invalid("Choose a supported program source and at most one .list file.")
    for name in auxiliary:
        if name.lower().endswith((".tmconfig", ".list", ".sh", ".pl", ".pm", ".cgi", ".py", ".o", ".s",
                                  ".f95", ".cc", ".cpp", ".cxx")) or name.startswith("tmconfig"):
            invalid(f"Choose a header or data file instead of {name}. Upload settings in the configuration field.")
    if len({stem_of(name).casefold() for name in sources}) != len(sources):
        invalid("Give each compiled source a distinct object filename.")
    if lists:
        case = lists[0]
        members = [member for line in text(files[case], case).splitlines() if not line.startswith("#")
                   for member in line.split(" ") if member]
        if sorted(members) != sorted(sources):
            invalid("The .list must name each uploaded program source exactly once, separated by spaces.")
    elif len(sources) > 1:
        case = stem_of(sources[0]) + ".list"
        files[case] = (" ".join(sources) + "\n").encode()
    else:
        case = sources[0]
    stem = stem_of(case)
    reserved = {stem + suffix for suffix in ("", ".err", ".out", ".out.1", ".out.2", ".err.master", ".out.master",
                                             ".out.diff", ".env", ".compile.sh", ".link.sh", ".run.sh")}
    if reserved.intersection(files):
        invalid("An input filename conflicts with a generated runtime or compiler file.")
    return case, members if lists else sources, auxiliary


def change(role, path, data, before=None):
    return {"role": role, "path": str(path), "mode": before["mode"] if before else 0o644,
            "before_sha256": before and before["sha256"], "content_base64": base64.b64encode(data).decode()}


def check_unit(checkout, revision, unit, case, changes):
    # Inspect the Git tree, including names hidden by a case-insensitive host.
    names = git(checkout, "ls-tree", "-rz", "--name-only", revision, "--", "cti_groups/Regression")
    paths = {PurePosixPath(name.decode(errors="surrogateescape")) for name in names.split(b"\0") if name}
    parents = {parent for path in paths for parent in path.parents}
    targets = {PurePosixPath(item["path"]) for item in changes}
    expected = targets | {parent for target in targets for parent in target.parents}
    occupied = {str(path).casefold() for path in paths}
    directories = {str(path).casefold() for path in parents}
    if (any(str(path).casefold() in occupied for path in expected)
            or any(str(path).casefold() in directories for path in targets | (expected - parents))):
        conflict("existing_test", "A file or differently cased path already exists in the target unit.")
    if any(path.parent == unit / "Src" and stem_of(path.name).casefold() == stem_of(case).casefold()
           and (path.suffix[1:] in FRONTENDS or path.suffix == ".list") for path in paths):
        conflict("existing_test", "That test name already exists with another source extension.")
    # The resolver applies tmconfig.list after discovering source files. An
    # alias can replace the uploaded definition or consume it as a component.
    aliases = unit / "tmconfig.list"
    if aliases in paths:
        _, raw = git_file(checkout, revision, str(aliases))
        inputs = {path.name.casefold() for path in targets if path.parent == unit / "Src"}
        for line in text(raw, aliases).splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            name, _, members = line.partition(":")
            if (stem_of(name.strip()).casefold() == stem_of(case).casefold()
                    or name.strip().casefold() in inputs or inputs.intersection(members.casefold().split())):
                conflict("existing_test", "An existing tmconfig.list test conflicts with the uploaded sources.")
    if unit / "Src" in parents:
        return
    if unit in parents or any(ancestor / "Src" in parents for ancestor in unit.parents):
        invalid("Choose a regression unit or create a new unit beneath a group.")
    parent = unit.parent / "tmconfig"
    before, data = git_file(checkout, revision, str(parent))
    content = text(data, parent)
    lines = content.splitlines(keepends=True)
    rows = [index for index, line in enumerate(lines) if re.match(r"^\s*CHILDREN\b", line)]
    if len(rows) != 1:
        invalid("Choose an existing unit or a group with one literal CHILDREN setting.")
    index = rows[0]
    match = re.fullmatch(r'([ \t]*CHILDREN[ \t]*=[ \t]*)("?)([A-Za-z0-9_.+ \t-]*)\2([ \t]*\r?\n?)', lines[index])
    if not match:
        invalid("Use a reviewed draft for a dynamic parent CHILDREN list.")
    children = match[3].split()
    if unit.name in children:
        return
    if unit.name.casefold() in {name.casefold() for name in children}:
        invalid("Match the spelling of the existing child unit.")
    value = " ".join([*children, unit.name])
    lines[index] = match[1] + match[2] + value + match[2] + match[4]
    changes.append(change("parent_enrollment", parent, "".join(lines).encode(), before))


def preview(service, body, registry):
    fields = {"unit", "sources", "outputs", "diagnostics", "config", "options", "author", "email", "comment", "mode"}
    if not isinstance(body, dict) or set(body) - fields:
        invalid("Use only the fields on the Add tests form.")
    unit = checked_path(body.get("unit"))
    if (len(unit.parts) < 2 or unit.parts[0] != "Regression"
            or any(part.startswith("-") or part.casefold() in {"src", "masters", "tmconfig"} for part in unit.parts)):
        invalid("Enter a regression unit such as Regression/Hello.")
    mode = body.get("mode")
    if mode not in ("run", "compile", "diagnostic"):
        invalid("Choose a run, compile or diagnostic test.")
    metadata = {}
    for key in ("author", "email", "comment"):
        value = body.get(key, "")
        if (not isinstance(value, str) or len(value) > (2000 if key == "comment" else 200)
                or any(not c.isprintable() and not (key == "comment" and c == "\n") for c in value)):
            invalid(f"Enter a shorter, readable {key}.")
        metadata[key] = value.strip()
    sources = uploads(body.get("sources"))
    outputs = uploads(body.get("outputs", []))
    diagnostics = uploads(body.get("diagnostics", []))
    case, ordered_sources, auxiliary = source_files(sources)
    stem = stem_of(case)
    metadata["test"] = f"{unit}/{case}"
    options = settings(body, registry)
    run = mode == "run"
    if (outputs and not run) or (diagnostics and mode != "diagnostic"):
        invalid("Choose runtime outputs for Run or a diagnostic master for a compiler rejection.")
    if not run and any(key.startswith("RUN_") and key != "RUN_TESTS" for key in options):
        invalid("Use runtime options only when compiling and running a test.")
    if mode == "diagnostic" and case.endswith(".list"):
        invalid("Choose a single program source for a compiler rejection.")
    if diagnostics:
        master = stem + ".err"
        if not case.endswith((".c", ".i")) or set(diagnostics) != {master} or not diagnostics[master]:
            invalid(f"Register one C compiler rejection with a nonempty {master} diagnostic master.")
        metadata["diagnostic"] = {"baseline": master, "phase": "compile"}
    if outputs:
        qualifiers = options.get("RUNTIME_OUTPUT_QUALIFIERS", "").split()
        if len(set(qualifiers)) != len(qualifiers) or any(key not in options for key in qualifiers):
            invalid("Supply a value for each distinct runtime master qualifier.")
        suffix = options.get("OUTPUT_MASTER_SUFFIX", "out")
        runtime = stem + "." + suffix
        if any(name in sources for name in (runtime, runtime + ".1", runtime + ".2", runtime + ".diff")):
            invalid("The runtime output filename conflicts with an uploaded input.")
        expected = ".".join([stem, *(options[name] for name in qualifiers), suffix])
        pattern = r"\.".join([re.escape(stem), *(VALUES[key] for key in qualifiers), suffix])
        if expected not in outputs or any(not re.fullmatch(pattern, name) for name in outputs):
            invalid(f"Supply {expected} and only matching qualified versions of that runtime master.")
        if options.get("RUN_TESTS_NEG") == "true":
            invalid("Runtime rejection tests cannot compare output masters.")
        metadata["outputs"] = sorted(outputs)
        metadata["output_padding"] = options.get("RUN_TESTS_PAD_OUTPUT") == "true"
        if metadata["output_padding"]:
            outputs = {name: b"\n" + data + b"\n" for name, data in outputs.items()}
        options["MASTER_FILE_PATH"] = "../Masters"
        options["OUTPUT_MASTER_SUFFIX"] = suffix
        options.setdefault("RUNTIME_OUTPUT_QUALIFIERS", "")
    elif options.keys() & {"RUNTIME_OUTPUT_QUALIFIERS", "OUTPUT_MASTER_SUFFIX"}:
        invalid("Upload output masters to customize their names.")
    if options.get("RUN_STDIN_INPUT") and options["RUN_STDIN_INPUT"] not in auxiliary:
        invalid("Upload the runtime input file alongside the source.")
    # A registered diagnostic declaration owns both the expected compiler exit
    # and stderr comparison. Without a master use the ordinary CT_NEG check.
    required = {"LINK_TESTS": run, "RUN_TESTS": run, "CT_CHECK_EXIT": True, "CT_DIFF": False,
                "CT_NEG": mode == "diagnostic" and not diagnostics, "OUTPUT_COMPARE": bool(outputs)}
    if run:
        required["RUN_TESTS_CHECK_EXIT"] = True
        options.setdefault("RUN_TESTS_PAD_OUTPUT", "false")
    for key, flag in required.items():
        value = str(bool(flag)).lower()
        if options.setdefault(key, value) != value:
            invalid(f"{mode} with these masters requires {key}={value}.")
    if "TEST_AUXFILES" in options:
        if sorted(options["TEST_AUXFILES"].split()) != sorted(auxiliary):
            invalid("TEST_AUXFILES must name the uploaded companion files exactly once.")
    elif auxiliary:
        options["TEST_AUXFILES"] = " ".join(auxiliary)
    # Keep the reviewed expectations with the plan, independent of the
    # checkout, UI and inherited options used at submission or replay.
    metadata["contract"] = {
        "mode": mode, "negative_run": options.get("RUN_TESTS_NEG") == "true",
        "sources": [{"path": f"groups/{unit}/Src/{name}", "sha256": sha256(sources[name])}
                    for name in ordered_sources],
        "masters": {f"groups/{unit}/Masters/{name}": sha256(data)
                    for name, data in {**outputs, **diagnostics}.items()},
        "padding": metadata.get("output_padding"),
    }
    sources[stem + ".tmconfig"] = "".join(f'{key}="{value}"\n' for key, value in sorted(options.items())).encode()
    base = PurePosixPath("cti_groups") / unit
    changes = [change("source", base / "Src" / name, data) for name, data in sources.items()]
    changes.extend(change("master", base / "Masters" / name, data) for name, data in {**outputs, **diagnostics}.items())
    revision = service.head()
    check_unit(service.checkout, revision, base, case, changes)
    return service.prepare({"backend": "git", "family": "regression", "unit": str(unit),
                            "base_revision": revision, "changes": changes}, enrollment=metadata)
