"""Submit built-in Classic regression units to Java dTM using Python only.

This is a small, literal-options client for the ``TM.py -d`` command. It builds
the same native phase recipes used by the Python harness, stages them in the
Classic campaign directory, submits the unit group to Java dTM, and runs the
worker side through ``Scripts/drivers/regression.py`` using Python only.
"""

import getpass
import json
import os
import re
import shlex
import socket
import subprocess
import sys
from pathlib import Path

from .adapters.native_recipe import build_recipe
from .adapters.regression_catalog import GLOBAL, RegressionCatalog, raw_option
from .snapshots import Entry, INPUT_ROOT
from .store import canonical

HOME = Path(__file__).resolve().parents[1]

DEFAULTS = {
    "SELECTIONS": "Regression/lno",
    "TESTS": "bug15841.c bug16160.c",
    "SKIP_SELECTIONS": "",
    "LANG_TYPE": "ALL",
    "EXT_TO_FE": "c:CC i:CC C:CXX cc:CXX cxx:CXX cpp:CXX f:FC f90:FC F:FC F90:FC i90:FC for:FC FOR:FC s:CC",
    "OPT_LEVEL": "2",
    "CTI_OPT_SIGN": "-",
    "DATA_MODE": "",
    "DATA_MODE_MAPPING": "",
    "DATA_MODE_CHECK": "false",
    "MASTER_FILE_PATH": "../Masters",
    "ERROR_COMPARE_SCRIPT": "errDiff.py",
    "OUTPUT_COMPARE_SCRIPT": "outDiff.py",
    "OUTPUT_COMPARE": "true",
    "RUN_TESTS": "true",
    "RUN_TESTS_CHECK_EXIT": "true",
    "RUN_TESTS_PAD_OUTPUT": "true",
    "RUN_TESTS_CHECK_CORE": "true",
    "LINK_TESTS": "true",
    "LINK_TESTS_EXE": "false",
    "TIME_LIMIT": "10",
    "CC": "/usr/bin/gcc",
    "CXX": "/usr/bin/g++",
    "FC": "/bin/false",
    "CC_OPTIONS": "-include stdio.h",
    "CXX_OPTIONS": "",
    "FC_OPTIONS": "",
    "DTM_POOL": "Default",
    "DTM_PRIORITY": "2",
    "DTM_OPSYS": "Linux_SLES",
    "DTM_CPUARCH": "x86_64",
    "DTM_SERVICE": "native",
    "CURRENT_VIEW": "None",
    "LANG": "C",
    "LC_ALL": "C",
}

VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


def expand(value, environment):
    def replace(match):
        name = match[1] or match[3]
        fallback = match[2] if match[1] and match[2] is not None else ""
        return str(environment.get(name, fallback))
    return VARIABLE.sub(replace, value)


def parse_assignments(path, environment):
    values = {}
    pending = ""
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if pending:
            line = pending + " " + line.strip()
            pending = ""
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.rstrip().endswith("\\"):
            pending = line.rstrip()[:-1]
            continue
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        if not words:
            continue
        if words[0] == "export":
            words = words[1:]
        for word in words:
            key, separator, value = word.partition("=")
            if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                continue
            values[key] = expand(value, environment)
    return values


def parse_command(argv):
    settings = {
        "file": None, "extra_files": [], "early": {}, "late": {}, "work": None,
        "log": None, "pool": None, "subcommand": "run", "id": None, "local": False,
    }
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "-d":
            continue
        if arg == "-nod":
            settings["local"] = True
            continue
        if arg.startswith("-d="):
            settings["pool"] = arg[3:] or None
        elif arg == "-f":
            settings["file"] = argv[index]
            index += 1
        elif arg == "-xf":
            settings["extra_files"].append(argv[index])
            index += 1
        elif arg == "-x":
            item = argv[index]
            index += 1
            key, separator, value = item.partition("=")
            if not separator:
                raise ValueError(f"Expected NAME=VALUE after -x, got {item!r}")
            settings["late"][key] = value
        elif arg == "-px":
            item = argv[index]
            index += 1
            key, separator, value = item.partition("=")
            if not separator:
                raise ValueError(f"Expected NAME=VALUE after -px, got {item!r}")
            settings["early"][key] = value
        elif arg == "-w":
            settings["work"] = argv[index]
            index += 1
        elif arg == "-l":
            settings["log"] = argv[index]
            index += 1
        elif arg == "-id":
            settings["id"] = argv[index]
            index += 1
        elif arg in ("-m",):
            index += 1
        elif arg in ("-nomail", "-s", "-c"):
            continue
        elif arg in ("-h", "-help", "--help"):
            settings["help"] = True
        elif arg in ("run", "clean", "test_setting"):
            settings["subcommand"] = arg
        elif arg.startswith("-"):
            raise ValueError(f"Unsupported Classic option for TM.py -d: {arg}")
        elif "=" in arg and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", arg):
            key, _, value = arg.partition("=")
            settings["late"][key] = value
        else:
            raise ValueError(f"Unsupported argument for TM.py -d: {arg}")
    return settings


def load_entries(groups):
    entries = {}
    root = Path(groups)
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.startswith("."):
            continue
        entries["groups/" + relative] = Entry(path.stat().st_mode & 0o777, path.read_bytes())
    return entries


def rewrite_path(value, groups):
    text = str(value)
    prefix = INPUT_ROOT + "/groups/"
    if text.startswith(prefix):
        return str(Path(groups) / text[len(prefix):])
    if text.startswith("groups/"):
        return str(Path(groups) / text[len("groups/"):])
    return text


def _collect_script_tests(unit, options, groups, cti_home):
    source = Path(groups) / unit / "Src"
    hook_name = raw_option(options, "SCRIPT_TEST_COLLECTION_HOOK", "")
    candidates = []
    if hook_name:
        hook = Path(hook_name)
        if hook.is_absolute():
            candidates.append(hook)
        else:
            candidates.extend((Path(cti_home) / "Scripts/utils" / hook_name,
                               Path(groups) / hook_name))
    candidates.append(source / "collect.sh")
    executable = next((path for path in candidates
                       if path.is_file() and os.access(path, os.X_OK)), None)
    if executable is None:
        raise ValueError(f"Cannot access or execute script test collection hook for {unit}"
                         + (f": {hook_name}" if hook_name else ""))
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
           "CTI_HOME": str(cti_home), "CTI_GROUPS": str(groups), "LANG": "C", "LC_ALL": "C"}
    completed = subprocess.run([str(executable), str(source)], cwd=str(source), env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
    if completed.returncode:
        raise ValueError(f"Script test collection hook for {unit} exited with "
                         f"status {completed.returncode}: {completed.stderr.strip()}")
    return {"tests": completed.stdout.split(), "hook": hook_name}


def build_manifest(groups, cti_home, effective):
    registry = Path(cti_home) / "conf/TestLevelCustomizableOptions.conf"
    customizable = [line.partition("@")[0] for line in registry.read_text().splitlines() if "@" in line]
    allowed = set(customizable) | GLOBAL | {"ERROR_OUTPUT_QUALIFIERS", "RUNTIME_OUTPUT_QUALIFIERS"}
    base = {}
    for key, value in effective.items():
        if key in allowed or key.startswith(("Regression_", "Applications_", "Perf_", "ScriptSuites_")):
            base[key] = {"value": str(value), "origin": "TM.py -d"}
    base["CTI_HOME"] = {"value": "/opt/cti", "origin": "TM.py -d"}
    base["CTI_GROUPS"] = {"value": INPUT_ROOT + "/groups", "origin": "TM.py -d"}
    entries = load_entries(groups)

    def collect_scripts(unit, options):
        return _collect_script_tests(unit, options, groups, cti_home)

    catalog = RegressionCatalog(entries, base, customizable, collect_scripts).resolve()
    units = {}
    for test in catalog["tests"]:
        if test.get("driver") == "script":
            # The Python script driver collects and executes tests itself; the
            # Java worker does not consume a native phase recipe for these units.
            units.setdefault(test["unit"], []).append({"id": test["id"], "name": test["name"]})
            continue
        recipe = build_recipe(test, entries, native_only=True)
        recipe["files"] = [[rewrite_path(source, groups), destination]
                           for source, destination in recipe.get("files", [])]
        recipe["baseline"] = {destination: rewrite_path(source, groups) if source else source
                              for destination, source in recipe.get("baseline", {}).items()}
        recipe["environment"].update(CTI_HOME=str(cti_home), CTI_GROUPS=str(groups),
                                     PATH=effective.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                                     LC_ALL="C", LANG="C")
        units.setdefault(test["unit"], []).append({"id": test["id"], "name": test["name"], "recipe": recipe})
    return {"schema": "opencti.tm-classic-python/v1",
            "cti_home": str(cti_home), "cti_groups": str(groups), "units": units}


def write_env(path, values):
    lines = []
    for key in sorted(values):
        value = str(values[key]).replace('"', "'")
        lines.append(f'export {key}="{value}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def recv_line(stream, context):
    raw = stream.readline()
    if not raw:
        raise OSError(f"dTM server closed the connection while {context}")
    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
    command, separator, message = line.partition("%")
    return command, message if separator else ""


class SiteConfig:
    def __init__(self):
        sys.path.insert(0, str(HOME / "dtm/lib"))
        from dtm_classic import ClassicConfig
        self.config = ClassicConfig()
        self.host, self.port = self.config.endpoint()

    @property
    def path(self):
        return self.config.path


def classic_main(argv):
    settings = parse_command(argv)
    if settings.get("help"):
        print("Usage: TM.py -d|-nod [-f options_file] [-x NAME=VALUE] [-w work_dir] [-l log_file] [run]")
        return 0
    try:
        config = SiteConfig()
    except (OSError, ValueError, KeyError) as error:
        print(f"TM.py -d: {error}", file=sys.stderr)
        return 2
    groups = Path(os.environ.get("CTI_GROUPS") or (HOME / "cti_groups")).resolve()
    cti_home = HOME
    environment = {
        "CTI_HOME": str(cti_home),
        "CTI_GROUPS": str(groups),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C",
        "LC_ALL": "C",
    }
    effective = dict(DEFAULTS)
    effective.update(settings["early"])
    if settings["file"]:
        effective.update(parse_assignments(settings["file"], {**environment, **effective}))
    for extra in settings["extra_files"]:
        effective.update(parse_assignments(extra, {**environment, **effective}))
    effective.update(settings["late"])
    for key, value in list(effective.items()):
        if isinstance(value, str):
            effective[key] = expand(value, {**environment, **effective})
    groups = Path(effective.get("CTI_GROUPS") or os.environ.get("CTI_GROUPS") or (HOME / "cti_groups")).resolve()
    environment["CTI_GROUPS"] = str(groups)
    pool = settings["pool"] or effective.get("DTM_POOL") or "Default"
    if settings["subcommand"] == "test_setting":
        for key in sorted(effective):
            print(f"{key}={effective[key]}")
        return 0
    work = settings["work"]
    log = settings["log"]
    if settings["id"]:
        work = work or f"{settings['id']}.work"
        log = log or f"{settings['id']}.log"
    work = Path(work or "tm.work").resolve()
    log = Path(log or "tm.log").resolve()
    if work.exists() and any(work.iterdir()):
        raise ValueError(f"Work directory exists and is not empty: {work}")
    if log == work or work in log.parents:
        raise ValueError("Keep the summary log outside the work directory")
    work.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    messages = work / "TMmsgs"
    messages.mkdir(mode=0o700)
    manifest = build_manifest(groups, cti_home, effective)
    (work / "py-recipes.json").write_text(canonical(manifest).decode(), encoding="utf-8")
    unit_names = sorted(manifest["units"])
    (work / "TMUnits").write_text("".join(f"{index}  {unit}\n" for index, unit in enumerate(unit_names, 1)))
    for index, unit in enumerate(unit_names, 1):
        tests = manifest["units"][unit]
        (messages / f"enumfile.{index}").write_text("".join(test["id"] + "\n" for test in tests))
    runtime_env = {
        **effective,
        **environment,
        "TEST_WORK_DIR": str(work),
        "SAVED_TEST_WORK_DIR": str(work),
        "DTM_WORKDIR": effective.get("DTM_WORKDIR", "/tmp/dTM"),
        "DTM_CONF": str(config.path),
        "DTM_WORKER_DRIVER": "python",
        "SHELL": "/bin/sh",
        "CTI_SHELL": "/bin/sh",
        "LOG": str(log),
        "TM_INVOKER": os.environ.get("TM_INVOKER") or getpass.getuser(),
        "DTM_POOL": pool,
    }
    write_env(work / "TMEnv", runtime_env)
    user = runtime_env["TM_INVOKER"]
    priority = str(effective.get("DTM_PRIORITY", "2"))
    osys = str(effective.get("DTM_OPSYS", "Linux_SLES"))
    arch = str(effective.get("DTM_CPUARCH", "x86_64"))
    service = str(effective.get("DTM_SERVICE", "native"))
    view = str(effective.get("CURRENT_VIEW", "None"))
    job = Path(settings["file"]).name if settings["file"] else "tm-py"
    group = "%".join(["OPENGRP", user, priority, pool, osys, arch, "null", "0",
                      str(log), service, view, str(work), job, "0"])
    if any("\n" in field or "\r" in field or "%" in field for field in
           (user, priority, pool, osys, arch, str(log), service, view, str(work), job)):
        raise ValueError("A Classic dTM request field contains an unsupported character")
    if settings["local"]:
        import subprocess
        local_env = {str(key): str(value) for key, value in runtime_env.items()}
        local_env.update(SAVED_TEST_WORK_DIR=str(work), TEST_WORK_DIR=str(work), SHELL="/bin/sh")
        for index, unit in enumerate(unit_names, 1):
            local_env["CTI_MSGS_FILE"] = str(messages / f"result.{index}")
            completed = subprocess.run(
                [sys.executable, "-B", str(HOME / "Scripts/drivers/meta-driver.py"),
                 "-unit", unit, "-uid", str(index)],
                cwd=str(work), env=local_env)
            if completed.returncode not in (0, 17):
                print(f"TM.py local unit {unit} exited with status {completed.returncode}", file=sys.stderr)
    else:
        with socket.create_connection((config.host, config.port), timeout=15) as connection:
            connection.settimeout(300)
            with connection.makefile("rwb") as stream:
                stream.write((group + "\n").encode("utf-8"))
                stream.flush()
                while True:
                    command, message = recv_line(stream, "opening the group")
                    if command == "MSG":
                        print(message)
                    elif command == "GRPOPEN":
                        break
                    elif command == "FAIL":
                        raise ValueError(f"dTM rejected the group: {message}")
                for unit in unit_names:
                    stream.write(("RUN%" + unit + "\n").encode("utf-8"))
                    stream.flush()
                    while True:
                        command, message = recv_line(stream, f"submitting {unit}")
                        if command == "ACCEPT":
                            print(f"Accepted: {message}")
                            break
                        if command == "MSG":
                            print(message)
                        elif command == "FAIL":
                            raise ValueError(f"dTM rejected {unit}: {message}")
                stream.write(b"CLSGRP\n")
                stream.flush()
                remaining = len(unit_names)
                while remaining:
                    command, message = recv_line(stream, "waiting for unit completion")
                    if command in ("MSG", "TASKOUT"):
                        print(message)
                    elif command == "FINISH":
                        remaining -= 1
                        print(f"Finished: {message}")
                        match = re.match(r"([0-9]+)\.([0-9]+)\.(\S+)", message)
                        if match:
                            task = match.group(2)
                            run_out = work / f"runUTM.out.{task}"
                            if run_out.is_file():
                                print(run_out.read_text(errors="replace"))
                    elif command == "FAIL":
                        raise ValueError(f"dTM request failed: {message}")
    summary = []
    for index in range(1, len(unit_names) + 1):
        path = messages / f"result.{index}"
        if path.is_file():
            summary.extend(path.read_text(errors="replace").splitlines())
    passed = sum(1 for line in summary if line.endswith(" SuccessExec"))
    failed = len(summary) - passed
    import time
    log.write_text(
        f"# TOTAL TESTS={len(summary)}, PASS={passed}, FAIL={failed}, RUNNING=0\n"
        + "".join(line + "\n" for line in summary)
        + f"# End Time was {time.strftime('%a %b %d %H:%M:%S %Y')}\n",
        encoding="utf-8")
    for line in summary:
        print(line)
    print(f"TM.py completed: {len(summary)} tests, {passed} passed, {failed} failed")
    return 0 if failed == 0 and len(summary) > 0 else 1
