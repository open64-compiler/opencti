"""Inventory shipped Classic CGI and Perl paths and their static source references."""

import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = {"Scripts", "bin", "conf", "cti", "cti_perf", "cti_regression",
               "dtm", "lib", "tools", "web", "www"}
SCRIPT_SUFFIXES = {".cgi", ".pl", ".pm"}
PACKAGE = re.compile(rb"(?m)^\s*package\s+([A-Za-z_][A-Za-z0-9_:]*)\s*;")
PERL_SHEBANG = re.compile(rb"^#!.*\bperl[0-9.]*(?:\s|$)")


def source_path(path):
    if path.suffix == ".md":
        return False
    if path.parts[0] == "cti_groups":
        return path.name == "tmconfig" or path.suffix == ".opt"
    return path.parts[0] in SOURCE_DIRS or path in {Path("configure.pl"), Path("configure.py")}


def family(path):
    if path.parts[:2] == ("Scripts", "drivers"):
        return "Classic test drivers"
    if (path.parts[:2] == ("bin", "www") or path.parts[0] in {"lib", "www"}
            or path in {Path("tools/export-classic-schedule"), Path("tools/export-classic-schedule.pl")}):
        return "Classic web and metadata"
    if path.parts[0] == "dtm":
        return "Classic scheduler and workers"
    if path.parts[0] == "cti":
        return "Native compatibility admission"
    if path == Path("configure.pl"):
        return "Classic configuration entry point"
    return "Classic test manager and suite utilities"


def references(path, source, symbol):
    name = re.escape(path.name.encode())
    literal = re.compile(rb"(?<![A-Za-z0-9_.-])" + name + rb"(?![A-Za-z0-9_.-])")
    imported = (re.compile(rb"\b(?:use|require)\s+" + re.escape(symbol) + rb"\b")
                if symbol else None)
    return [candidate.as_posix() for candidate, data in source.items()
            if candidate != path and (literal.search(data) or (imported and imported.search(data)))]


def main():
    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    paths = sorted({Path(name) for name in raw.decode().split("\0") if name})
    source = {path: (ROOT / path).read_bytes() for path in paths if source_path(path)
              and not (ROOT / path).is_symlink() and (ROOT / path).is_file()}
    scripts = [path for path in paths if path.suffix.lower() in SCRIPT_SUFFIXES]
    perl_shebangs = {path for path, data in source.items()
                     if PERL_SHEBANG.match(data.split(b"\n", 1)[0])}
    installed_source = sorted(path for path in set(scripts) | perl_shebangs
                              if path in source and path.parts[0] != "cti_groups")
    groups = {}
    entry_points, modules, programs = {}, {}, {}
    for path in installed_source:
        groups.setdefault(family(path), []).append(path.as_posix())
        if path.suffix in {".cgi", ".pm"}:
            match = PACKAGE.search(source[path]) if path.suffix == ".pm" else None
            callers = references(path, source, match[1] if match else None)
            table = entry_points if path.suffix == ".cgi" else modules
            table[path.as_posix()] = callers
        elif path.suffix == ".pl" or path in perl_shebangs:
            programs[path.as_posix()] = references(path, source, None)
    excluded = {}
    for path in scripts:
        if path not in installed_source:
            excluded[path.parts[0]] = excluded.get(path.parts[0], 0) + 1
    aliases = {}
    for path in paths:
        link = ROOT / path
        if not source_path(path) or not link.is_symlink():
            continue
        target = link.resolve(strict=False)
        if target.is_relative_to(ROOT):
            relative = target.relative_to(ROOT)
            if relative in perl_shebangs or any(relative in item.parents for item in perl_shebangs):
                aliases[path.as_posix()] = relative.as_posix()
    print(json.dumps({
        "production_paths_by_family": groups,
        "total_production_paths": len(installed_source),
        "excluded_paths_with_cgi_pl_pm_suffix_by_top_level_directory": excluded,
        "cgi_static_references": entry_points,
        "cgi_perl_entry_points": [path for path in entry_points if Path(path) in perl_shebangs],
        "perl_module_static_references": modules,
        "perl_program_static_references": programs,
        "perl_shebangs_outside_cgi_pl_pm": sorted(
            path.as_posix() for path in perl_shebangs if path.suffix.lower() not in SCRIPT_SUFFIXES),
        "symlink_aliases_to_perl_files_or_directories_containing_them": aliases,
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
