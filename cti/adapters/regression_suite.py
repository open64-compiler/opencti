"""Opt-in Perl-free extensions for one registered C regression suite."""

import json
from pathlib import PurePosixPath
import re

from .regression_catalog import fail, path_name
from ..worker_profiles import LINUX_ARCH, native_compiler_path

MANIFEST = "regression-suite.json"
CASE_KEYS = {"pre_compile", "post_run", "auxiliary", "output_filters", "diagnostic", "allow_overrides", "pgo", "tools", "assembly"}


def image_path(path):
    return (isinstance(path, str) and re.fullmatch(r"/(?:usr/bin|usr/local/bin|opt)/[A-Za-z0-9_./+-]+", path)
            and str(PurePosixPath(path)) == path and ".." not in PurePosixPath(path).parts)


def registration(entries, *, direct_linux=False):
    entry = entries[MANIFEST]
    try:
        if entry.data is None or len(entry.data) > 16384:
            raise ValueError("expected a regular file of at most 16 KiB")
        value = json.loads(entry.data)
        multi = isinstance(value, dict) and value.get("schema") == "opencti.regression-suite/v2"
        if multi:
            if set(value) != {"schema", "worker", "cases"}:
                raise ValueError("v2 requires unit-qualified case IDs")
        elif (not isinstance(value, dict) or set(value) != {"schema", "unit", "worker", "cases"}
              or value["schema"] != "opencti.regression-suite/v1"):
            raise ValueError("expected opencti.regression-suite/v1 or v2")
        else:
            path_name(value["unit"])
        worker = value["worker"]
        if (not isinstance(worker, dict) or not {"platform", "compiler"} <= set(worker) <= {"platform", "compiler", "core_mib"}
                or not isinstance(worker["platform"], str) or worker["platform"] not in LINUX_ARCH):
            raise ValueError("expected a Linux worker platform and compiler")
        if "core_mib" in worker and (type(worker["core_mib"]) is not int or not 1 <= worker["core_mib"] <= 2):
            raise ValueError("core_mib must be 1 or 2")
        compiler = worker["compiler"]
        valid_compiler = native_compiler_path if direct_linux else image_path
        if not valid_compiler(compiler):
            raise ValueError("compiler must be a canonical executable path for the selected worker")
        cases = value["cases"]
        if not isinstance(cases, dict) or not cases:
            raise ValueError("expected at least one registered case")
        for name, spec in cases.items():
            if multi:
                unit, _, filename = name.rpartition("/")
                path_name(unit)
                basename(filename)
            else:
                basename(name)
            if not isinstance(spec, dict) or not spec or set(spec) - CASE_KEYS:
                raise ValueError(f"{name}: unsupported or empty case declaration")
            if "assembly" in spec:
                if set(spec) - {"assembly", "allow_overrides"} or spec.get("allow_overrides"):
                    raise ValueError(f"{name}: assembly checks require a fixed, standalone compile-only case")
                assembly_checks(spec["assembly"])
            tools = spec.get("tools", [])
            if (not isinstance(tools, list) or len(tools) > 8 or any(not image_path(path) for path in tools)
                    or len(set(tools)) != len(tools)):
                raise ValueError(f"{name}: tools must be distinct canonical executable paths inside the image")
            if "pgo" in spec and (spec["pgo"] != "gcc-v1" or set(spec) != {"pgo"}):
                raise ValueError(f"{name}: gcc-v1 PGO requires a standalone case declaration")
            if "allow_overrides" in spec and (type(spec["allow_overrides"]) is not bool
                                               or (spec["allow_overrides"] and "diagnostic" in spec)):
                raise ValueError(f"{name}: only non-diagnostic cases can enable compiler overrides")
        return value
    except ValueError as exc:
        fail("invalid_regression_suite", f"{MANIFEST}: {exc}")


def assembly_checks(rules):
    if (not isinstance(rules, list) or not 1 <= len(rules) <= 8
            or any(not isinstance(rule, dict) or set(rule) != {"mnemonic", "count"}
                   or not isinstance(rule["mnemonic"], str)
                   or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,31}", rule["mnemonic"])
                   or type(rule["count"]) is not int or not 0 <= rule["count"] <= 1000
                   for rule in rules)
            or len({rule["mnemonic"] for rule in rules}) != len(rules)):
        raise ValueError("Assembly checks require one to eight distinct literal mnemonics and counts")


def basename(name):
    path = path_name(name)
    if "/" in path or path.startswith("-"):
        fail("invalid_regression_suite", f"Expected a filename, got {path}")
    return path


def attach(catalog, manifest):
    for test in catalog["tests"]:
        multi = manifest["schema"] == "opencti.regression-suite/v2"
        case = manifest["cases"].get(test["id"] if multi else test["name"])
        if ((not multi and test["unit"] != manifest["unit"]) or case is None or test.get("driver", "regression") != "regression"
                or any(source["frontend"] != "CC" for source in test["sources"])):
            fail("unqualified_regression_case", f'{test["id"]}: select only registered C regression cases')
        test["regression_extension"] = case
        worker = manifest["worker"]
        for key, value in {"CC": worker["compiler"],
                           "CTI_TARGET_ARCH": LINUX_ARCH[worker["platform"]]}.items():
            test["options"][key] = {"value": value, "origin": MANIFEST}


class Extension:
    def __init__(self, test, entries, files):
        self.test = test
        self.entries = entries
        self.files = files
        self.spec = test["regression_extension"]

    def invalid(self, message):
        fail("invalid_regression_suite", f'{self.test["id"]}: {message}')

    def entry(self, folder, name):
        path = f'groups/{self.test["unit"]}/{folder}/{basename(name)}'
        entry = self.entries.get(path)
        if entry is None or entry.data is None:
            fail("missing_regression_dependency", f'{self.test["id"]}: required regular file {path}')
        return path, entry

    def stage(self, path, name):
        if any(destination == name and source != path for source, destination in self.files):
            self.invalid(f"staged dependency collides with {name}")
        if [path, name] not in self.files:
            self.files.append([path, name])

    def helper(self, name):
        path, entry = self.entry("Src", name)
        shebang = entry.data.partition(b"\n")[0]
        if not entry.mode & 0o111 or shebang not in (b"#!/bin/sh", b"#!/bin/bash", b"#!/usr/bin/python3"):
            self.invalid(f"{name}: expected an executable with a supported non-Perl shebang")
        self.stage(path, name)
        return "./" + name

    def hook(self, name):
        if name not in self.spec:
            return None
        hook = self.spec[name]
        if not isinstance(hook, dict) or set(hook) != {"script", "outputs"}:
            self.invalid(f"{name}: expected a script and generated outputs")
        outputs = self.names(hook["outputs"], name)
        if name == "pre_compile" and any(not output.endswith(".h") for output in outputs):
            self.invalid("pre_compile outputs must be headers")
        return [self.helper(hook["script"])], outputs

    def names(self, value, role):
        if not isinstance(value, list) or not 1 <= len(value) <= 8:
            self.invalid(f"{role}: expected one to eight filenames")
        names = [basename(name) for name in value]
        if len(set(names)) != len(names):
            self.invalid(f"{role}: duplicate filename")
        return names

    def auxiliary(self):
        if "auxiliary" not in self.spec:
            return []
        names = self.names(self.spec["auxiliary"], "auxiliary")
        for name in names:
            if not name.endswith(".c"):
                self.invalid(f"{name}: auxiliary sources must be C")
            path, _ = self.entry("Src", name)
            if [path, name] in self.files:
                self.invalid(f"{name}: auxiliary source is already part of the primary test")
            self.stage(path, name)
        return names

    def filters(self):
        if "output_filters" not in self.spec:
            return []
        return [self.helper(name) for name in self.names(self.spec["output_filters"], "output_filters")]

    def diagnostic(self):
        if "diagnostic" not in self.spec:
            return None
        spec = self.spec["diagnostic"]
        if (not isinstance(spec, dict) or not {"baseline", "exit_code"} <= set(spec) <= {"baseline", "exit_code", "phase"}
                or spec.get("phase", "compile") not in ("compile", "link")
                or type(spec["exit_code"]) is not int or not 1 <= spec["exit_code"] <= 125):
            self.invalid("diagnostic requires a baseline, an exit_code from 1 to 125, and an optional compile or link phase")
        path, entry = self.entry("Masters", spec["baseline"])
        if not entry.data:
            self.invalid("diagnostic baseline is empty")
        return path, spec["exit_code"], spec.get("phase", "compile")
