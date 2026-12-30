"""Shared helpers for the Python Classic application and script drivers."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
from urllib.parse import quote

from .adapters.native_regression import STOCK_COMPARATORS, Options, output_comparison

ROOT = Path(__file__).resolve().parents[1]
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


def expand(value, environment):
    def repl(match):
        name = match[1] or match[3]
        fallback = match[2] if match[1] and match[2] is not None else ""
        return str(environment.get(name, fallback))
    return VARIABLE.sub(repl, value)


def parse_tmconfig(path, environment):
    values = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("%"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = expand(value, {**environment, **values})
    return values


def load_unit_options(unit, env, *, test=None):
    """Load hierarchical unit/test tmconfig values without executing hooks."""
    environment = {str(k): str(v) for k, v in env.items()}
    groups = Path(environment.get("CTI_GROUPS", ""))
    path = groups
    settings = dict(environment)
    prefixes = []
    for part in unit.split("/"):
        path = path / part
        if not path.is_dir():
            continue
        values = parse_tmconfig(path / "tmconfig", settings)
        settings.update(values)
        prefixes.append(re.sub(r"[^A-Za-z0-9_]", "_", part) + "_")
        prefix = "_".join(prefixes)
        for key in list(settings):
            if key.startswith(prefix) and len(key) > len(prefix):
                name = key[len(prefix):]
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    settings[name] = settings[key]
        if test:
            name = Path(test).name
            stem = name.rsplit(".", 1)[0] if "." in name else name
            settings.update({k: expand(v, settings) for k, v in parse_tmconfig(path / "Src" / (stem + ".tmconfig"), settings).items()})
        if path.name == "Src":
            break
    if test:
        name = Path(test).name
        stem = name.rsplit(".", 1)[0] if "." in name else name
        # Test-level override variables can be set directly in the environment.
        for prefix in (re.sub(r"[^A-Za-z0-9_]", "_", unit) + "_" + re.sub(r"[^A-Za-z0-9_]", "_", stem) + "_",
                       re.sub(r"[^A-Za-z0-9_]", "_", unit) + "_"):
            for key in list(environment):
                if key.startswith(prefix):
                    name_opt = key[len(prefix):]
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name_opt):
                        settings[name_opt] = environment[key]
    settings["CTI_HOME"] = environment.get("CTI_HOME", str(ROOT))
    settings["CTI_GROUPS"] = environment.get("CTI_GROUPS", str(groups))
    return settings


def truthy(value):
    return str(value).strip().lower() in {"true", "1", "yes", "on"}


def classify_flags(settings):
    data_mode = settings.get("DATA_MODE", "")
    mapping = {}
    for token in settings.get("DATA_MODE_MAPPING", "").split():
        key, sep, value = token.partition("/")
        if sep:
            mapping[key] = value
    data_flag = settings.get("DATA_MODE_FLAG") or mapping.get(data_mode, data_mode)
    sign = settings.get("CTI_OPT_SIGN", "-")
    level = settings.get("OPT_LEVEL", "")
    flags = []
    if data_flag:
        flags.extend(shlex.split(data_flag))
    if level:
        flags.append(f"{sign}O{level}")
    extra = {
        "EXTRA_FLAGS": " ".join(flags),
        "EXTRA_CFLAGS": settings.get("CC_OPTIONS", ""),
        "EXTRA_CXXFLAGS": settings.get("CXX_OPTIONS", ""),
        "EXTRA_FFLAGS": settings.get("FC_OPTIONS", ""),
    }
    libs = settings.get("LIBS", "")
    for key in ("CC_OPTIONS", "CXX_OPTIONS", "FC_OPTIONS"):
        libs += " " + settings.get(key, "")
    extra["EXTRA_LIBS"] = " ".join(libs.split())
    return extra


def resolve_helper(name, settings):
    if not name:
        return None
    path = Path(name)
    if path.suffix.lower() in {".pl", ".pm"}:
        return None
    if path.is_absolute():
        return path if path.is_file() else None
    home = Path(settings.get("CTI_HOME", str(ROOT)))
    candidates = [home / "Scripts/utils" / name, Path(settings.get("CTI_GROUPS", "")) / name]
    cwd = Path(settings.get("TEST_WORK_DIR", "."))
    candidates.append(cwd / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def run_hook(name, settings, args, cwd):
    path = resolve_helper(name, settings)
    if path is None or not os.access(path, os.X_OK):
        return f"cannot access or execute hook {name}"
    try:
        result = subprocess.run([str(path), *[str(arg) for arg in args]], cwd=cwd, env=settings,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        return str(exc)
    if result.returncode:
        if result.returncode < 0:
            return f"terminated by signal {-result.returncode}"
        sys.stderr.write(result.stderr.decode("utf-8", errors="replace"))
        return f"exited with status {result.returncode}"
    return None


def treelink(source, destination):
    """Mirror CTI::treelink: link regular/symlink entries and skip .svn."""
    source = Path(source)
    destination = Path(destination)
    if not source.exists() and not source.is_symlink():
        raise FileNotFoundError(source)
    root = source.resolve() if source.is_dir() or source.is_symlink() and source.is_dir() else source
    if source.is_dir() and not source.is_symlink():
        root = source
    root = root.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name != ".svn")
        current_path = Path(current)
        relative = current_path.relative_to(root)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        # Directory symlinks inside the source tree need to stay links.
        kept = []
        for name in list(dirs):
            entry = current_path / name
            if entry.is_symlink():
                target = target_dir / name
                if not target.exists() and not target.is_symlink():
                    target.symlink_to(entry.resolve() if False else entry)
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            entry = current_path / name
            target = target_dir / name
            if target.exists() or target.is_symlink():
                continue
            target.symlink_to(entry)


def save_environment(path, settings, extras=None):
    environment = {str(k): str(v) for k, v in settings.items()}
    if extras:
        environment.update({str(k): str(v) for k, v in extras.items()})
    lines = ["# Classic saved environment"]
    for key in sorted(environment):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        lines.append(f"export {key}={shlex.quote(environment[key])}")
    Path(path).write_text("\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def record_result(unit, name, tag, case_dir, result_file):
    """Write the case result file and append the message line."""
    tag = (tag or "ScriptInternalError").strip().splitlines()[0]
    result = Path(case_dir) / (name + ".result")
    result.write_text(tag + "\n")
    line = f"{unit} {tag}\n" if name == Path(unit).name else f"{unit}/{name} {tag}\n"
    if result_file:
        try:
            with open(result_file, "a", encoding="utf-8") as out:
                out.write(line)
        except OSError:
            pass
    return tag


def result_from_report(report, default="Incomplete"):
    verdict = report.get("verdict")
    if verdict == "passed":
        return "SuccessExec"
    if verdict == "cancelled":
        return "Cancelled"
    if verdict == "failed":
        return report.get("tag") or default
    return report.get("tag") or default


def organise_workspace(case_dir, destination, *, directory_test=False, name=None, clean=False, success=False):
    """Move a completed test directory into the saved unit layout."""
    case_dir = Path(case_dir)
    destination = Path(destination)
    if directory_test:
        final = destination / (name or case_dir.name)
        if case_dir == final:
            return
        if final.exists() or final.is_symlink():
            return
        case_dir.rename(final)
        return
    if clean and success:
        shutil.rmtree(case_dir, ignore_errors=True)
        return
    destination.mkdir(parents=True, exist_ok=True)
    for item in sorted(case_dir.iterdir(), key=lambda p: p.name):
        target = destination / item.name
        if target.exists() or target.is_symlink():
            # Preserve the previous artifact and retain the new collision in staging.
            staging = destination / ".cti-relocate.collision" / "workspace"
            staging.mkdir(parents=True, exist_ok=True)
            target2 = staging / item.name
            if item.is_symlink():
                if not (target2.exists() or target2.is_symlink()):
                    target2.symlink_to(os.readlink(item))
                item.unlink()
            else:
                if target2.is_dir():
                    shutil.rmtree(target2)
                shutil.move(str(item), str(target2))
            continue
        shutil.move(str(item), str(target))
    try:
        case_dir.rmdir()
    except OSError:
        shutil.rmtree(case_dir, ignore_errors=True)


def run_application(unit, env):
    settings = load_unit_options(unit, env)
    extra = classify_flags(settings)
    settings.update(extra)
    test_work = Path(settings["TEST_WORK_DIR"])
    source = Path(settings.get("UNITSRCPATH") or (Path(settings["CTI_GROUPS"]) / unit / "Src"))
    unit_work = test_work / unit
    unit_work.mkdir(parents=True, exist_ok=True)
    result_file = settings.get("CTI_MSGS_FILE")
    enum_file = settings.get("CTI_ENUMFILE")
    name = Path(unit).name
    if enum_file:
        Path(enum_file).write_text(unit + "\n")
        return 0
    # Source links are staged into the per-unit work directory.
    treelink(source, unit_work)
    # Application setup hooks run before any compile/run phase.
    for hook in shlex.split(settings.get("APPLICATION_SETUP_HOOKS", "")):
        problem = run_hook(hook, settings, [unit, str(unit_work)], unit_work)
        if problem:
            sys.stderr.write(f"APPLICATION_SETUP_HOOKS hook {hook}: {problem}\n")
            record_result(unit, name, "ScriptInternalError", unit_work, result_file)
            return 0
    iterations = settings.get("MULTIPLE_ITERATIONS", "1") or "1"
    try:
        iterations = int(iterations)
    except ValueError:
        iterations = 1
    if iterations < 1:
        iterations = 1
    clean = truthy(settings.get("CLEAN", "false"))
    run_tests = truthy(settings.get("RUN_TESTS", "true"))

    def make_command(target, env_values):
        make = None
        configured = env_values.get("CTI_GMAKE")
        if configured:
            make = configured
        else:
            home = Path(env_values.get("CTI_HOME", str(ROOT)))
            gmake = home / "bin/gmake"
            if gmake.is_file() and os.access(gmake, os.X_OK) and Path("/usr/bin/gmake").is_file():
                make = str(gmake)
            else:
                make = shutil.which("gmake") or shutil.which("make") or "make"
        command = [make]
        wrapper = env_values.get("MAKEWRAPPER")
        if wrapper:
            command += ["-f", wrapper]
        parallel = env_values.get("TEST_PARALLEL_FACTOR")
        if parallel and parallel != "0":
            command += ["-j", parallel]
        command.append(target)
        for key in ("CC", "CXX", "FC"):
            if key in env_values and env_values[key]:
                command.append(f"{key}={env_values[key]}")
        if env_values.get("CTI_AR"):
            command.append(f"AR={env_values['CTI_AR']}")
        for key in ("EXTRA_FLAGS", "EXTRA_CFLAGS", "EXTRA_CXXFLAGS", "EXTRA_FFLAGS", "EXTRA_LIBS"):
            command.append(f"{key}={env_values.get(key, '')}")
        command += ["SIMULATOR=", f"GMAKEROOT={Path(env_values.get('CTI_HOME', str(ROOT))) / 'Scripts/gmake'}",
                    "LOCAL_OPT=", "OPT="]
        for key in shlex.split(env_values.get("UNIT_MAKEVARS", "")):
            if env_values.get(key):
                command.append(f"{key}={env_values[key]}")
        return command

    final_tag = "SuccessExec"
    for hook in shlex.split(settings.get("RUN_TESTS_HOOKS", "")):
        problem = run_hook(hook, settings, [unit], unit_work)
        if problem:
            sys.stderr.write(f"RUN_TESTS_HOOKS hook {hook}: {problem}\n")
            final_tag = "ScriptInternalError"
            break
    for iteration in range(1, iterations + 1 if final_tag == "SuccessExec" else 1):
        if final_tag == "ScriptInternalError":
            break
        itertag = "" if iterations == 1 else f".iter_{iteration}"
        iteration_env = dict(settings)
        if iterations > 1:
            iteration_env["ITERATION"] = str(iteration)
        env_file = unit_work / f"{name}{itertag}.env"
        save_environment(env_file, iteration_env, extra)
        # Iteration hooks
        if iterations > 1:
            for phase, key in (("pre", "PRE_ITERATION_HOOKS"), ("post", "POST_ITERATION_HOOKS")):
                for hook in shlex.split(iteration_env.get(key, "")):
                    params = [iteration, unit] if phase == "pre" else [iteration, unit]
                    problem = run_hook(hook, iteration_env, params, unit_work)
                    if problem:
                        sys.stderr.write(f"{key} hook {hook}: {problem}\n")
                        final_tag = "ScriptInternalError"
                        break
                if final_tag == "ScriptInternalError":
                    break
            if final_tag == "ScriptInternalError":
                break
        if final_tag == "ScriptInternalError":
            break
        compile_sh = unit_work / f"{name}{itertag}.compile.sh"
        run_sh = unit_work / f"{name}{itertag}.run.sh"
        compile_cmd = make_command("compile", iteration_env)
        run_cmd = make_command("validate", iteration_env)
        compile_log = f"{name}{itertag}.comp.err"
        run_log = f"{name}{itertag}.run.out"
        result_name = f"{name}{itertag}.result"
        compile_sh.write_text(
            "#!/bin/bash\n"
            f"cd -- {shlex.quote(str(unit_work))}\n"
            f". ./{shlex.quote(env_file.name)}\n"
            f"{shlex.join(compile_cmd)} > {shlex.quote(compile_log)} 2>&1\n"
            "status=$?\n"
            "if [ \"$status\" -ne 0 ]; then printf '%s\\n' CompileErr > " + shlex.quote(result_name) + "; exit 1; fi\n"
            "exit 0\n")
        run_sh.write_text(
            "#!/bin/bash\n"
            f"cd -- {shlex.quote(str(unit_work))}\n"
            f". ./{shlex.quote(env_file.name)}\n"
            "marker=./compare.results\n"
            f"if [ -e \"$marker\" ] || [ -L \"$marker\" ]; then if [ -L \"$marker\" ] || [ ! -f \"$marker\" ]; then printf '%s\\n' ExecErr > " + shlex.quote(result_name) + "; exit 1; fi; previous=$(mktemp -d ./.cti-previous-compare.XXXXXX) || exit 1; mv \"$marker\" \"$previous/compare.results\" || exit 1; fi\n"
            f"{shlex.join(run_cmd)} > {shlex.quote(run_log)} 2>&1\n"
            "status=$?\n"
            "if [ \"$status\" -ne 0 ]; then printf '%s\\n' ExecErr > " + shlex.quote(result_name) + "; exit 1; fi\n"
            "if [ ! -f \"$marker\" ] || [ -L \"$marker\" ]; then printf '%s\\n' ExecErr > " + shlex.quote(result_name) + "; exit 1; fi\n"
            "if [ -s \"$marker\" ]; then printf '%s\\n' DiffPgmOut > " + shlex.quote(result_name) + "; exit 1; fi\n"
            "printf '%s\\n' SuccessExec > " + shlex.quote(result_name) + "\n"
            "exit 0\n")
        for script in (compile_sh, run_sh):
            os.chmod(script, 0o775)
        compile_result = subprocess.run([str(compile_sh)], cwd=unit_work)
        if compile_result.returncode:
            final_tag = "CompileErr"
            record_result(unit, name, final_tag, unit_work, result_file)
            break
        if run_tests:
            run_result = subprocess.run([str(run_sh)], cwd=unit_work)
            tag_file = unit_work / result_name
            tag = tag_file.read_text().strip() if tag_file.is_file() else "ExecErr"
            if run_result.returncode or tag != "SuccessExec":
                final_tag = tag or "ExecErr"
                record_result(unit, name, final_tag, unit_work, result_file)
                break
        if iterations > 1 and final_tag == "SuccessExec":
            for hook in shlex.split(iteration_env.get("POST_ITERATION_HOOKS", "")):
                problem = run_hook(hook, iteration_env, [iteration, unit], unit_work)
                if problem:
                    sys.stderr.write(f"POST_ITERATION_HOOKS hook {hook}: {problem}\n")
                    final_tag = "ScriptInternalError"
                    break
            if final_tag == "ScriptInternalError":
                break
    if final_tag == "SuccessExec":
        failure = False
        for iteration in range(1, iterations + 1):
            tag_file = unit_work / (f"{name}.result" if iterations == 1 else f"{name}.iter_{iteration}.result")
            if tag_file.is_file() and tag_file.read_text().strip() != "SuccessExec":
                final_tag = tag_file.read_text().strip()
                failure = True
                break
        if not failure:
            record_result(unit, name, final_tag, unit_work, result_file)
    if clean and final_tag == "SuccessExec":
        shutil.rmtree(unit_work, ignore_errors=True)
    return 0


def _values(text):
    try:
        return shlex.split(text or "")
    except ValueError:
        return (text or "").split()


def _canonical_selection(name):
    if name.startswith("/"):
        return None
    parts = [part for part in name.split("/") if part and part != "."]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _refine_tests(unit, tests, settings):
    include = _values(settings.get("TESTS", ""))
    if include:
        wanted = set(include)
        tests = [test for test in tests if test in wanted]
    skip = _values(settings.get("SKIP_SELECTIONS", ""))
    if skip:
        skipped = {_canonical_selection(path) for path in skip} - {None}
        kept = []
        for test in tests:
            canonical = _canonical_selection(unit + "/" + test)
            if canonical is None or canonical not in skipped:
                kept.append(test)
        tests = kept
    return tests


def _write_result_line(result_file, line):
    if not result_file:
        return
    try:
        with open(result_file, "a", encoding="utf-8") as out:
            out.write(line + "\n")
    except OSError:
        pass


def _pattern_name(testbase, tag, settings, test):
    parts = [testbase]
    for key in _values(settings.get("RUNTIME_OUTPUT_QUALIFIERS", "")):
        if key == "COMPILER_VERSION" and settings.get("EXT_TO_FE_DRIVER") == "FC":
            continue
        value = settings.get(key, "")
        if value:
            parts.append(value)
    parts.append(tag)
    return ".".join(parts)


def _locate_master(testbase, tag, settings, source, test):
    if truthy(settings.get("OUTPUT_MASTER_EMPTY", "false")):
        return None, True, ""
    name = _pattern_name(testbase, tag, settings, test)
    directories = _values(settings.get("MASTER_FILE_PATH", "../Masters"))
    search = [Path(part) if Path(part).is_absolute() else source / part for part in directories]
    expected = search[0] / name if search else Path(name)
    for directory in search:
        candidate = directory / name
        if candidate.is_file():
            return candidate, False, ""
    return None, False, str(expected)


def _resolve_comparator(name, settings):
    if not name:
        name = "outDiff.py"
    tools = Path(settings.get("CTI_HOME", str(ROOT))) / "Scripts/utils"
    relative = str(name).removeprefix(str(tools) + "/").removeprefix("/opt/cti/Scripts/utils/")
    stem, extension = os.path.splitext(relative)
    for stock in (stem, "HPT/" + stem):
        if stock in STOCK_COMPARATORS and extension in ("", ".pl", ".py"):
            return resolve_helper(str(tools / (stock + ".py")), settings)
    # Never choose an arbitrary similarly named file for a retired extension.
    if extension.lower() in (".pl", ".pm"):
        return None
    path = resolve_helper(name, settings)
    if path is None and "/" not in name:
        for base in (tools, tools / "HPT"):
            for candidate in (base / name, base / (Path(name).stem + ".py")):
                if candidate.is_file():
                    return candidate
    return path


def _write_compare_script(path, output_name, testbase, tag, master_name, filters, comparator, test, result_name, no_master):
    script = f'''#!/usr/bin/env python3
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

OUTPUT = {output_name!r}
RESULT = {result_name!r}
MASTER = {master_name!r}
RAW = {f'{testbase}.raw.{tag}'!r}
FILTERS = {filters!r}
COMPARATOR = {str(comparator)!r}
TEST = {test!r}
MISSING_MASTER = {no_master!r}

def fail(work, tag):
    try:
        (work / RESULT).write_text(tag + "\\n")
    except OSError:
        pass
    sys.stderr.write(tag + "\\n")
    raise SystemExit(1)

def main():
    cwd = Path.cwd()
    alternate = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None
    if alternate:
        work = Path(tempfile.mkdtemp(prefix=".cti-compare.", dir=str(cwd)))
        source = Path(alternate)
        if not source.is_absolute():
            source = cwd / source
        try:
            shutil.copyfile(source, work / OUTPUT)
        except OSError:
            fail(work, "CompareInternalError")
    else:
        work = cwd
        output = work / OUTPUT
        if not output.is_file():
            fail(work, "FilterInternalError" if FILTERS else "CompareInternalError")
    current = work / OUTPUT
    master_arg = None
    if MASTER != "/dev/null":
        source_master = (cwd / MASTER) if not os.path.isabs(MASTER) else Path(MASTER)
        if not source_master.is_file():
            fail(work, MISSING_MASTER)
        if alternate:
            master_arg = work / Path(MASTER).name
            try:
                shutil.copyfile(source_master, master_arg)
            except OSError:
                fail(work, "CompareInternalError")
        else:
            master_arg = source_master
    if FILTERS:
        try:
            shutil.copy2(current, work / RAW)
        except OSError:
            fail(work, "FilterInternalError")
        for index, filter_path in enumerate(FILTERS, 1):
            destination = work / f"{{OUTPUT}}.filt.{{index}}"
            holder = Path(tempfile.mkdtemp(prefix=".cti-filter.", dir=str(work)))
            try:
                staged = holder / current.name
                shutil.copyfile(current, staged)
                result = subprocess.run([filter_path, str(staged)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if result.returncode:
                    fail(work, "FilterInternalError")
                destination.write_bytes(result.stdout)
                shutil.copyfile(destination, current)
            finally:
                shutil.rmtree(holder, ignore_errors=True)
    command = [COMPARATOR, TEST, str(current), str(master_arg) if master_arg else "/dev/null"]
    result = subprocess.run(command, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        fail(work, "CompareInternalError")
    reply = result.stdout.decode("utf-8", errors="replace").strip()
    if reply:
        import re
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", reply):
            fail(work, "CompareInternalError")
        (work / RESULT).write_text(reply + "\\n")
        raise SystemExit(1)
    if alternate:
        (work / RESULT).write_text("SuccessExec\\n")
    raise SystemExit(0)

if __name__ == "__main__":
    main()
'''
    path.write_text(script)
    os.chmod(path, 0o755)


def _write_invoker_script(path, invoker, test, testbase, outfile, check_exit, env_name):
    body = f'''#!/bin/bash
cd -- "$(dirname -- "$0")" || exit 1
. ./{env_name}
INVOKER={shlex.quote(str(invoker))}
TEST_CASE={shlex.quote(test)}
OUTFILE={shlex.quote("./" + outfile)}
RESULTFILE={shlex.quote("./" + testbase + ".result")}
CHECK_EXIT={1 if check_exit else 0}
capture_dir=$(mktemp -d ./.cti-invoker.XXXXXX) || exit 1
write_result() {{
    if [ -d "$RESULTFILE" ]; then
        printf 'Cannot write script verdict %s\\n' "$RESULTFILE" >&2
        return 1
    fi
    printf '%s\\n' "$1" > "$capture_dir/result" &&
        mv -f "$capture_dir/result" "$RESULTFILE"
}}
invoker_error() {{
    printf '%s\\n' "$1" >&2
    write_result ScriptInternalError
    if ! rmdir "$capture_dir" 2>/dev/null; then
        printf 'Script capture retained in %s\\n' "$capture_dir" >&2
    fi
    exit 1
}}
if [ ! -f "$INVOKER" ] || [ ! -x "$INVOKER" ]; then
    invoker_error "Cannot execute script invoker $INVOKER"
fi
if [ -L "$OUTFILE" ] || {{ [ -e "$OUTFILE" ] && [ ! -f "$OUTFILE" ]; }}; then
    invoker_error "Cannot publish script output $OUTFILE"
fi
invoker_status=0
"$INVOKER" "$TEST_CASE" > "$capture_dir/stdout" 2> "$capture_dir/stderr" || invoker_status=$?
if ! cat "$capture_dir/stdout" "$capture_dir/stderr" > "$capture_dir/output"; then
    invoker_error "Cannot combine captured script output"
fi
if [ -L "$OUTFILE" ] || [ -d "$OUTFILE" ] || ! mv -f "$capture_dir/output" "$OUTFILE"; then
    invoker_error "Cannot publish script output $OUTFILE"
fi
status=0
if [ "$CHECK_EXIT" -eq 1 ] && [ "$invoker_status" -ne 0 ]; then
    write_result ScriptTestFailure || invoker_error "Cannot publish script failure verdict"
    status=$invoker_status
fi
if [ "$CHECK_EXIT" -eq 1 ] && [ "$invoker_status" -ne 0 ]; then
    rm -f "$capture_dir/stdout" "$capture_dir/stderr"
    rmdir "$capture_dir" 2>/dev/null || true
    exit "$status"
fi
rm -f "$capture_dir/stdout" "$capture_dir/stderr"
rmdir "$capture_dir" 2>/dev/null || true
exit "$status"
'''
    path.write_text(body)
    os.chmod(path, 0o755)


def _collect_tests(settings, source):
    hook_name = settings.get("SCRIPT_TEST_COLLECTION_HOOK", "")
    if not hook_name:
        return None, "SCRIPT_TEST_COLLECTION_HOOK is missing"
    hook = resolve_helper(hook_name, settings)
    if hook is None or not os.access(hook, os.X_OK):
        return None, f"cannot access or execute script test collection hook {hook_name}"
    try:
        result = subprocess.run([str(hook), str(source)], cwd=source, env=settings,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        return None, f"cannot start script test collection hook {hook}: {exc}"
    if result.stderr:
        sys.stderr.write(result.stderr.decode("utf-8", errors="replace"))
    if result.returncode:
        if result.returncode < 0:
            reason = f"terminated by signal {-result.returncode}"
        else:
            reason = f"exited with status {result.returncode}"
        return None, f"script test collection hook {hook} for {source} failed: {reason}"
    tokens = []
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        for token in line.split():
            tokens.insert(0, token)
    return tokens, None


def run_script_driver(unit, env):
    settings = load_unit_options(unit, env)
    extra = classify_flags(settings)
    settings.update(extra)
    settings = {str(k): str(v) for k, v in settings.items()}
    test_work = Path(settings["TEST_WORK_DIR"])
    unit_work = test_work / unit
    unit_work.mkdir(parents=True, exist_ok=True)
    source = Path(settings.get("UNITSRCPATH") or (Path(settings["CTI_GROUPS"]) / unit / "Src"))
    result_file = settings.get("CTI_MSGS_FILE")
    enum_file = settings.get("CTI_ENUMFILE")
    tests, problem = _collect_tests(settings, source)
    if problem:
        sys.stderr.write(f"script-driver: {problem}\n")
        if enum_file:
            Path(enum_file).write_text("")
        _write_result_line(result_file, f"UNIT {unit} DriverInternalError")
        if not enum_file:
            record_result(unit, Path(unit).name, "DriverInternalError", unit_work, None)
        return 17
    tests = _refine_tests(unit, tests, settings)
    if enum_file:
        Path(enum_file).write_text("".join(f"{unit}/{test}\n" for test in tests))
        return 0
    if not tests:
        return 0
    clean = truthy(settings.get("CLEAN", "false"))
    for test in tests:
        test_work_env = {**env, **settings}
        settings_test = load_unit_options(unit, test_work_env, test=test)
        settings_test.update(classify_flags(settings_test))
        settings_test = {str(k): str(v) for k, v in settings_test.items()}
        testbase = test.rsplit(".", 1)[0] if "." in test else test
        src_item = source / test
        directory_test = src_item.is_dir()
        case_dir = unit_work / testbase
        if case_dir.exists() or case_dir.is_symlink():
            shutil.rmtree(case_dir, ignore_errors=True)
        case_dir.mkdir(parents=True)
        if directory_test:
            treelink(src_item, case_dir)
        else:
            files = [test] + _values(settings_test.get("TEST_AUXFILES", ""))
            for name in files:
                target = case_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() and not target.is_symlink():
                    target.symlink_to(source / name)
        test_settings = {**settings_test, "TESTNAME": test, "TEST_WORK_DIR": str(test_work)}
        env_file_name = f"{testbase}.env"
        save_environment(case_dir / env_file_name, test_settings, extra)
        # Run-level hooks for this case.
        for hook in shlex.split(test_settings.get("RUN_TESTS_HOOKS", "")):
            hproblem = run_hook(hook, test_settings, [unit, test], case_dir)
            if hproblem:
                sys.stderr.write(f"RUN_TESTS_HOOKS hook {hook}: {hproblem}\n")
                tag = "ScriptInternalError"
                record_result(unit, testbase, tag, case_dir, result_file)
                if directory_test:
                    pass
                else:
                    organise_workspace(case_dir, unit_work, clean=False, success=False)
                break
        else:
            invoker_name = test_settings.get("SCRIPT_TEST_INVOKER", "")
            if invoker_name.startswith("./"):
                invoker = case_dir / invoker_name[2:]
            else:
                invoker = resolve_helper(invoker_name, test_settings)
            if invoker is None or not invoker.is_file() or not os.access(invoker, os.X_OK):
                sys.stderr.write(f"script-driver: cannot execute script invoker {invoker_name}\n")
                tag = "ScriptInternalError"
                record_result(unit, testbase, tag, case_dir, result_file)
                if directory_test:
                    pass
                else:
                    organise_workspace(case_dir, unit_work, clean=False, success=False)
                continue
            outtag = test_settings.get("OUTPUT_MASTER_SUFFIX") or "out"
            outfile = f"{testbase}.{outtag}"
            invoker_script = case_dir / f"{testbase}.invoker.sh"
            check_exit = truthy(test_settings.get("RUN_TESTS_CHECK_EXIT", "false"))
            _write_invoker_script(invoker_script, invoker, test, testbase, outfile, check_exit, env_file_name)
            run = subprocess.run([str(invoker_script)], cwd=case_dir)
            tag_file = case_dir / f"{testbase}.result"
            tag = tag_file.read_text().strip() if tag_file.is_file() else None
            if tag is None:
                if run.returncode and check_exit:
                    tag = "ScriptTestFailure"
                elif not check_exit or run.returncode == 0:
                    if truthy(test_settings.get("OUTPUT_COMPARE", "true")):
                        master, empty, expected = _locate_master(testbase, outtag, test_settings, source, test)
                        master_name = f"{testbase}.{outtag}.master"
                        if empty:
                            master_link_name = "/dev/null"
                        elif master is None:
                            sys.stderr.write(f"Cannot find comparison master {expected}\n")
                            tag = "NoMasterOut"
                        else:
                            master_link_name = "./" + master_name
                            link = case_dir / master_name
                            if link.exists() or link.is_symlink():
                                link.unlink()
                            link.symlink_to(master)
                        if tag is None:
                            filters = []
                            for name in _values(test_settings.get("OUTPUT_FILTERS", "")):
                                helper = resolve_helper(name, test_settings)
                                if helper is None:
                                    sys.stderr.write(f"Cannot locate output filter {name}\n")
                                    tag = "FilterInternalError"
                                    break
                                filters.append(str(helper))
                        if tag is None:
                            comparator = _resolve_comparator(test_settings.get("OUTPUT_COMPARE_SCRIPT", "outDiff.py"), test_settings)
                            if comparator is None:
                                tag = "CompareInternalError"
                            else:
                                compare_script = case_dir / f"{testbase}.compare-{outtag}.sh"
                                _write_compare_script(compare_script, outfile, testbase, outtag, master_link_name,
                                                      filters, comparator, test, f"{testbase}.result", "NoMasterOut")
                                cmp = subprocess.run([str(compare_script)], cwd=case_dir)
                                tag_file = case_dir / f"{testbase}.result"
                                if tag_file.is_file():
                                    tag = tag_file.read_text().strip()
                                elif cmp.returncode:
                                    tag = "CompareInternalError"
                                else:
                                    tag = "SuccessExec"
                    else:
                        tag = "SuccessExec"
                elif run.returncode:
                    # invoker returned nonzero while exit checks were off is handled above.
                    tag = "ScriptInternalError"
            tag = tag or "SuccessExec"
            tag_file = case_dir / f"{testbase}.result"
            tag_file.write_text(tag + "\n")
            _write_result_line(result_file, f"{unit}/{test} {tag}")
            success = tag == "SuccessExec"
            if directory_test:
                if success and clean:
                    shutil.rmtree(case_dir, ignore_errors=True)
                elif testbase != test:
                    target = unit_work / test
                    if not target.exists():
                        case_dir.rename(target)
            else:
                organise_workspace(case_dir, unit_work, directory_test=False, clean=clean, success=success)
    return 0
