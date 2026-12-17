#!/usr/bin/env python3
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generate Classic SPEC CPU2006 CTI options using runspec's fake build."""

import argparse
from pathlib import Path
import re
import shlex
import subprocess


def compiler_defaults(config):
    compilers = {}
    for line in config.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = re.split(r"\s*=\s*", line, maxsplit=1)
            if key in {"CC", "CXX", "FC"}:
                compilers.setdefault(key, value.strip())
    return compilers


def parse_commands(lines, compilers, tune, benchmark, profile, debug):
    exports = []
    options = ""
    active = None
    test = compiler = ""
    for line in lines:
        if debug and active is not None:
            print(line)
        fake = re.search(r"%% Fake commands from options(\d*) ", line)
        building = re.match(r"\s*Building (\S+) " + re.escape(tune) + " ", line)
        option = re.fullmatch(r'echo "O: \S+?=\\"(.+)\\""', line)
        command = re.fullmatch(r'echo "C: (\S+?)=\\"(.+)\\""', line)
        prefix = f"SPEC_SPEC{benchmark}2006_{test}"
        if fake:
            active = fake[1] == "1"
        elif "%% End of fake output from options" in line:
            active = None
        elif 'echo "LINK: ' in line:
            if active == profile and options:
                exports.append(f'export {prefix}_{compiler}_OPTIONS="{options}"')
        elif building:
            test = building[1]
        elif active is not None and 'echo "COMP: ' in line:
            options = ""
        elif option and active is not None:
            options += " " + option[1]
        elif command:
            key, path = command.groups()
            key = "CXX" if key == "CXXC" else key
            if key in compilers:
                compiler = key
                override = f'export {prefix}_{key}="{path}"'
                if path != compilers[key] and override not in exports:
                    exports.append(override)
    return exports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", "-config", required=True, type=Path)
    parser.add_argument("--tune", "-tune", default="base")
    parser.add_argument("--benchmark", "-benchmark", default="int")
    parser.add_argument("--profile", "-profile", action="store_true")
    parser.add_argument("--debug", "-debug", action="store_true")
    args = parser.parse_args()
    command = ["runspec", f"--config={args.config}", "--tune", args.tune, "--action", "build", "--fake", args.benchmark]
    try:
        compilers = compiler_defaults(args.config)
        if args.debug:
            print(shlex.join(command) + " 2>&1")
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, check=True)
    except (OSError, subprocess.CalledProcessError, UnicodeError) as error:
        parser.exit(1, f"Unable to generate SPEC options: {error}\n")
    exports = parse_commands(result.stdout.splitlines(), compilers, args.tune, args.benchmark,
                             args.profile, args.debug)
    print("\n# CTI option file")
    print("".join(f"\nexport {key}={value}" for key, value in compilers.items()))
    print()
    for line in exports:
        print(line)
    print()


if __name__ == "__main__":
    main()
