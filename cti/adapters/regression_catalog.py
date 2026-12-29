"""Resolve the literal settings and stable test identities of a regression packet."""

from pathlib import PurePosixPath
import re
import shlex

from ..snapshots import INPUT_ROOT, NAME
from ..store import sha256

CTI_HOME = "/opt/cti"
GROUPS = INPUT_ROOT + "/groups"
GLOBAL = {
    "SELECTIONS", "UNITS", "CTI_TARGET_COMPILER", "CTI_OPT_SIGN", "CTI_TARGET_OS", "CTI_TARGET_ARCH",
    "CTI_TARGET_OS_RELEASE", "CTI_COMPILE_HOST_OS", "CTI_RUN_HOST_OS", "CTI_REPORT_PASSES", "COMPILER_VERSION",
    "DTM_CPUARCH", "DTM_OPSYS", "DTM_USE_REAL_WORKDIR", "DTM_SAVE_MSGS_DIR", "CLEAN", "SEND_LOG", "LC_ALL",
    "DATA_MODE_CHECK", "DISTRIBUTED_TM", "CHILDREN", "PATH", "APP_LANG", "CTI_AR",
}
KEY = re.compile(r"[A-Z_a-z][A-Z_a-z0-9]*")
CONFIG = re.compile(r"\s*(\w+)\s*=\s*(.*?)\s*")
TOKEN = re.compile(r"\w+:\w+", re.ASCII)
MAX_OPTION_BYTES = 16 * 1024
FRONTENDS = {"C": {"CC"}, "CXX": {"CXX"}, "FORTRAN": {"FC"}, "ASM": {"ASM"},
             "EXPLICIT": set(), "ALL": {"CC", "CXX", "FC"}}


class ResolutionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fail(code, message):
    raise ResolutionError(code, message)


def path_name(name):
    if not isinstance(name, str) or any(not NAME.fullmatch(part) or part in (".", "..") for part in name.split("/")):
        fail("unsupported_path", f"Expected a relative fixture path, got {name!r}")
    return name


def lines(entries, name):
    entry = entries.get(name)
    if entry is None:
        return
    if entry.data is None:
        fail("invalid_configuration", f"Expected a regular file at {name}")
    try:
        text = entry.data.decode()
    except UnicodeDecodeError as exc:
        raise ResolutionError("invalid_configuration", f"Expected UTF-8 text in {name}") from exc
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip() and not line.lstrip().startswith("#"):
            yield line, f"{name}:{number}"


def setting(text, origin):
    key, separator, value = text.partition("=")
    if not separator or not KEY.fullmatch(key):
        fail("invalid_option", f"Expected NAME=value at {origin}")
    if any(char in value for char in "\0\r\n") or len(value.encode()) > MAX_OPTION_BYTES:
        fail("invalid_option", f"Invalid or oversized value for {key} at {origin}")
    return key, {"value": value, "origin": origin}


def opt_assignments(entries, name):
    options = {}
    for line, origin in lines(entries, name):
        hint = f"{origin} requires explicit trusted legacy option evaluation"
        if any(sign in line for sign in "$`;|&<>~{}") or line.rstrip().endswith("\\"):
            fail("legacy_options_required", hint)
        try:
            words = shlex.split(line)
        except ValueError as exc:
            raise ResolutionError("legacy_options_required", hint) from exc
        if not words or words[0] != "export" or len(words) < 2:
            fail("legacy_options_required", hint)
        for word in words[1:]:
            if "=" not in word or not KEY.fullmatch(word.partition("=")[0]):
                fail("legacy_options_required", hint)
            key, item = setting(word, origin)
            options[key] = item
    return options


def config_value(line, origin):
    match = CONFIG.fullmatch(line)
    if not match or not KEY.fullmatch(match[1]):
        fail("unsupported_tmconfig", f"Expected a literal tmconfig setting at {origin}")
    value = match[2]
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if '"' in value:
        fail("unsupported_tmconfig", f"Embedded quoting needs separate qualification at {origin}")
    value = re.sub(r"\$\{(CTI_HOME|CTI_GROUPS)\}|\$(CTI_HOME|CTI_GROUPS)\b",
                   lambda match: {"CTI_HOME": CTI_HOME, "CTI_GROUPS": GROUPS}[match[1] or match[2]], value)
    if "$" in value or "`" in value or "\x00" in value:
        fail("unsupported_tmconfig", f"Dynamic tmconfig value at {origin}")
    return setting(match[1] + "=" + value, origin)


def configuration(entries, path, allowed, stem=None):
    options = {}
    for line, origin in lines(entries, path):
        if stem is not None:
            pattern, separator, line = line.partition(":")
            if not separator or not pattern.strip():
                fail("unsupported_tmconfig", f"Expected a pattern and setting at {origin}")
            if not re.fullmatch(re.escape(pattern.rstrip()).replace(r"\*", ".*"), stem):
                continue
        key, item = config_value(line, origin)
        if key not in allowed:
            fail("unsupported_option", f"{key} at {origin} requires the legacy resolver")
        options[key] = item
    return options


def raw_option(options, key, default=""):
    item = options.get(key)
    return item["value"] if item is not None else default


def override_scope(options, base, prefix, allowed):
    for name, item in base.items():
        if name.startswith(prefix):
            key = name[len(prefix):]
            if key in allowed:
                options[key] = item
            elif item["value"] and modified_option(key) in allowed:
                fail("unsupported_option", f"{name} at {item['origin']} requires the legacy resolver")


def modified_option(name):
    option = re.sub(r"^(EXTRA_PRE_|EXTRA_POST_)", "", name)
    option = re.sub(r"_(X?QUALIFIERS|ITERATION_[0-9]+)$", "", option)
    return option if option != name else None


def validate_option_roles(options, allowed):
    for key, item in options.items():
        if key in ("CTI_HOME", "CTI_GROUPS"):
            if item["value"] != {"CTI_HOME": CTI_HOME, "CTI_GROUPS": GROUPS}[key]:
                fail("external_option_path", f"{key} at {item['origin']} must refer to the captured worker layout")
            continue
        if key in allowed or key in GLOBAL or key.startswith(("Regression_", "Applications_", "Perf_", "ScriptSuites_")):
            continue
        fail("unsupported_option", f"{key} at {item['origin']} requires the legacy resolver")


def stem_of(filename):
    return re.sub(r"\.\w+$", "", filename, flags=re.ASCII)


def source_mapping(options):
    mapping = {}
    for token in raw_option(options, "EXT_TO_FE").split():
        if not TOKEN.fullmatch(token):
            fail("invalid_extension_map", f"Invalid EXT_TO_FE entry {token!r}")
        extension, frontend = token.split(":")
        if extension in mapping:
            fail("invalid_extension_map", f"Duplicate EXT_TO_FE extension {extension!r}")
        mapping[extension] = frontend
    if not mapping:
        fail("invalid_extension_map", "The effective EXT_TO_FE mapping is empty")
    return mapping


def read_file(entries, name):
    entry = entries.get(name)
    if entry is None or entry.data is None:
        fail("missing_test_input", f"The retained packet is missing {name}")
    return {"path": name, "sha256": sha256(entry.data), "mode": entry.mode}


class RegressionCatalog:
    def __init__(self, entries, base, customizable, collect_scripts=None):
        self.entries = entries
        self.base = base
        self.allowed = set(customizable) | {"ERROR_OUTPUT_QUALIFIERS", "RUNTIME_OUTPUT_QUALIFIERS"}
        self.collect_scripts = collect_scripts
        self.directories = {name for name, entry in entries.items() if entry.data is None}
        for name in entries:
            self.directories.update(str(parent) for parent in PurePosixPath(name).parents)
        validate_option_roles(base, self.allowed)

    def units(self):
        selections = raw_option(self.base, "SELECTIONS").split()
        if not selections:
            fail("selection_required", "Select a regression group or unit through SELECTIONS")
        if raw_option(self.base, "UNITS"):
            fail("unsupported_selection", "Use SELECTIONS for native discovery")
        skip = set(raw_option(self.base, "SKIP_SELECTIONS").split())
        units = set()
        visited = set()

        def children(path):
            prefix = f"{path}/" if path else ""
            value = configuration(self.entries, f"groups/{prefix}tmconfig", self.allowed)
            env = path.replace("/", "_") + "_CHILDREN" if path else "CHILDREN"
            return [prefix + child for child in raw_option(self.base, env, raw_option(value, "CHILDREN")).split()]

        def visit(path):
            path = path_name(path.rstrip("/"))
            if path in visited or path in skip:
                return
            visited.add(path)
            if f"groups/{path}/Src" in self.directories:
                units.add(path)
            elif f"groups/{path}" in self.directories:
                for child in children(path):
                    visit(child)
            else:
                fail("unknown_selection", f"The retained packet has no group or unit {path}")

        for path in children("") if selections == [".all."] else selections:
            visit(path)
        return sorted(units)

    def unit_options(self, unit):
        options = {key: item for key, item in self.base.items()
                   if key in self.allowed or key in GLOBAL or key in ("CTI_HOME", "CTI_GROUPS")}
        components = unit.split("/")
        for index in range(1, len(components) + 1):
            path = "/".join(components[:index])
            options.update(configuration(self.entries, f"groups/{path}/tmconfig", self.allowed))
            override_scope(options, self.base, re.sub(r"[^A-Za-z0-9_]", "_", path) + "_", self.allowed)
        return options

    def test_definitions(self, unit, options):
        prefix = f"groups/{unit}/Src/"
        mapping = source_mapping(options)
        try:
            frontends = set().union(*(FRONTENDS[name] for name in raw_option(options, "LANG_TYPE").split()))
        except KeyError as exc:
            raise ResolutionError("invalid_language", f"Unknown LANG_TYPE in {unit}: {exc.args[0]}") from exc
        definitions = {}
        for name, entry in self.entries.items():
            filename = name.removeprefix(prefix)
            if filename == name or "/" in filename or entry.data is None:
                continue
            if filename.endswith(".list"):
                sources = [piece for line, _ in lines(self.entries, name) for piece in line.split()]
                definitions[filename] = (sources, name)
            elif "." in filename and not filename.endswith(".tmconfig") and mapping.get(filename.rsplit(".", 1)[1]) in frontends:
                definitions[filename] = ([filename], name)
        list_path = f"groups/{unit}/tmconfig.list"
        for line, origin in lines(self.entries, list_path):
            filename, separator, sources = line.partition(":")
            filename = filename.strip()
            if not separator or not NAME.fullmatch(filename) or filename in (".", "..") or not sources.strip():
                fail("invalid_source_list", f"Expected test: sources at {origin}")
            definitions[filename] = (sources.split(), origin)
        components = set()
        for filename, (sources, origin) in definitions.items():
            if not sources:
                fail("invalid_source_list", f"Empty source list at {origin}")
            if len(sources) > 1 or sources != [filename]:
                components.update(sources)
        # Nested list aliases have order-dependent behavior in stock discovery.
        if any(test in definitions and definitions[test][0] != [test] for test in components):
            fail("invalid_source_list", f"Nested source-list aliases are unsupported in {unit}")
        selected = set(raw_option(options, "TESTS").split())
        skipped = set(raw_option(options, "SKIP_SELECTIONS").split())
        return [(name, *definitions[name]) for name in sorted(definitions.keys() - components)
                if (not selected or name in selected) and f"{unit}/{name}" not in skipped]

    def test_options(self, unit, name, unit_options):
        stem = stem_of(name)
        if not stem:
            fail("unsupported_path", f"Empty test name in {unit}/{name}")
        prefix = f"groups/{unit}/Src/"
        options = {**unit_options, **configuration(self.entries, f"groups/{unit}/tmconfig.env", self.allowed, stem),
                   **configuration(self.entries, prefix + stem + ".tmconfig", self.allowed)}
        override_scope(options, self.base, re.sub(r"[^A-Za-z0-9_]", "_", unit) + "_" + stem + "_", self.allowed)
        if raw_option(options, "MULTIPLE_ITERATIONS") not in ("", "1"):
            fail("unsupported_iterations", f"{unit}/{name} requires iteration-aware resolution")
        return options

    def test(self, unit, name, sources, origin, unit_options):
        prefix = f"groups/{unit}/Src/"
        options = self.test_options(unit, name, unit_options)
        mapping = source_mapping(options)
        source_files = []
        for filename in sources:
            extension = filename.rsplit(".", 1)[1] if "." in filename else ""
            frontend = mapping.get(extension, raw_option(options, "TEST_LANG"))
            if frontend not in ("CC", "CXX", "FC"):
                fail("unsupported_frontend", f"{unit}/{name} requires an unavailable frontend for {filename}")
            source_files.append({**read_file(self.entries, prefix + path_name(filename)), "frontend": frontend})
        auxiliary = raw_option(options, "TEST_AUXFILES").split()
        auxiliary += [raw_option(options, key) for key in ("RUN_STDIN_INPUT", "FLOW_DATA") if raw_option(options, key)]
        return {"id": f"{unit}/{name}", "unit": unit, "name": name, "definition": origin,
                "sources": source_files, "auxiliary": [read_file(self.entries, prefix + path_name(path))
                                                       for path in dict.fromkeys(auxiliary)],
                "options": options}

    def resolve(self, *, regression_only=False):
        cases = []
        units = self.units()
        for unit in units:
            options = self.unit_options(unit)
            driver = raw_option(options, "UNIT_DRIVER")
            # Pinned Git campaigns retain historical driver names as metadata.
            # Resolve only known aliases to the same native contracts.
            driver = {
                "regression.pl": "regression.py",
                "application.pl": "application.py",
                "script-driver.pl": "script-driver.py",
            }.get(driver, driver)
            if regression_only and driver != "regression.py":
                fail("unsupported_driver", f"{unit} uses {driver or 'an unconfigured driver'}; TM.py requires regression.py")
            if driver == "regression.py":
                cases.extend(self.test(unit, name, sources, origin, options)
                             for name, sources, origin in self.test_definitions(unit, options))
            elif driver == "application.py":
                if raw_option(options, "MULTIPLE_ITERATIONS"):
                    fail("unsupported_iterations", f"{unit}: application iterations require the legacy route")
                cases.append({"id": unit, "unit": unit, "name": unit.rsplit("/", 1)[-1], "driver": "application",
                              "options": options})
            elif driver == "script-driver.py" and self.collect_scripts:
                if raw_option(options, "MULTIPLE_ITERATIONS"):
                    fail("unsupported_iterations", f"{unit}: script iterations require the legacy route")
                collection = self.collect_scripts(unit, options)
                included = set(raw_option(options, "TESTS").split())
                excluded = set(raw_option(options, "SKIP_SELECTIONS").split())
                for name in collection["tests"]:
                    path = f"groups/{unit}/Src/{path_name(name)}"
                    if not (path in self.entries or path in self.directories):
                        fail("missing_test_input", f"The collector selected a missing input at {path}")
                    identifier = f"{unit}/{name}"
                    if (not included or name in included) and identifier not in excluded:
                        effective = self.test_options(unit, name, options)
                        if raw_option(effective, "MULTIPLE_ITERATIONS"):
                            fail("unsupported_iterations", f"{identifier}: script iterations require the legacy route")
                        cases.append({"id": identifier, "unit": unit, "name": name, "driver": "script",
                                      "options": effective, "collection": collection})
            else:
                fail("unsupported_driver", f"{unit} requires {driver or 'a configured unit driver'}")
        if not cases:
            fail("empty_selection", "No tests matched the effective selection")
        return {"units": units, "tests": cases}
