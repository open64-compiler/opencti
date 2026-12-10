#!/usr/bin/env python3
# ====================================================================
#
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# All Rights Reserved.
#
# Open64 is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# Open64 is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.

"""Configure a legacy OpenCTI deployment copy in place."""

import argparse
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import sys

from cti.store import atomic_write

TEMPLATES = (
    "conf/default.conf", "lib/CTI_global.env", "dtm/lib/DTM_global.env", "dtm/conf/dTM_conf.xml",
    "cti_regression/cti_regression.opt", "cti_regression/cti_regression.sched",
    "cti_perf/perf.rate.opt", "cti_perf/perf.speed.opt", "cti_perf/perf.sched",
    "dtm/www/cgi-bin/dTMState.php", "www/cgi-bin/start_tests.cgi", "doc/dtm_faq.html",
    "doc/add-test.html", "doc/schedule_file_setup.html", "doc/cti-application-import.txt",
)
RUNTIME_DIRS = ("Scripts", "bin", "conf", "cti_groups", "cti_perf", "cti_regression", "dtm", "lib", "www")
PERL_MODULES = ("HTML::Entities", "HTTP::Request::Common", "LWP::UserAgent",
                "Mail::Internet", "Mail::Util", "XML::Simple")
DEFAULT_PERL = "/usr/local/bin/perl"
TOKEN = re.compile(rb"\{CONFIGURE_([a-z]+)\}")
SIMPLE_VALUE = re.compile(r"[A-Za-z0-9_./:+,@%~=\[\]-]+")
JAVA_VERSION = re.compile(r'^(?:java|openjdk) version "((?:\d+\.)*\d+)', re.MULTILINE)


def answers(root, user, default_webroot):
    prompts = (
        ("ctihome", "CTI home path", str(root)),
        ("admin", "CTI admin user id", user),
        ("dtmserver", "dTM server hostname", socket.getfqdn()),
        ("port", "dTM server port number", "6969"),
        ("auxport", "dTM auxiliary port number", "6968"),
        ("perl", "Perl path", DEFAULT_PERL),
        ("javahome", "Java home path", os.environ.get("JAVA_HOME", "")),
        ("javaoptions", "Java options", "-Xmx768m"),
        ("loadmonport", "load daemon port number", "5010"),
        ("rsh", "Remote shell command", "/usr/bin/ssh"),
        ("webserver", "Web server hostname", ""),
        ("webaccount", "Web server user id", "www"),
        ("webroot", "Web server root path", default_webroot),
    )
    values = {}
    for key, label, default in prompts:
        while not (value := input(f"{label} [{default}]: ") or default):
            print("Enter a value.")
        values[key] = value
    for key, value in values.items():
        parts = value.split(" ") if key in ("javaoptions", "rsh") else [value]
        if any(part and not SIMPLE_VALUE.fullmatch(part) for part in parts) or not any(parts):
            raise ValueError(f"{key} contains characters the legacy deployment templates cannot safely use")
    for key in ("ctihome", "perl", "javahome"):
        if not Path(values[key]).is_absolute():
            raise ValueError(f"{key} must be an absolute path")
    for key in ("port", "auxport", "loadmonport"):
        if not values[key].isdecimal() or not 1 <= int(values[key]) <= 65535:
            raise ValueError(f"{key} must be a port number from 1 to 65535")
    return values


def check_tools(values):
    perl = values["perl"]
    missing = []
    for module in PERL_MODULES:
        result = subprocess.run([perl, "-e", f"use {module}"], capture_output=True, timeout=30)
        if result.returncode:
            missing.append(module)
    if missing:
        raise ValueError("Install the required Perl modules for the legacy workload: " + ", ".join(missing))
    print("SUCCESS: Required Perl modules found.")
    java = Path(values["javahome"]) / "bin/java"
    result = subprocess.run([java, "-version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
    match = JAVA_VERSION.search(result.stdout) if not result.returncode else None
    if not match:
        raise ValueError(f"Could not read the Java version from {java} -version")
    version = tuple(map(int, match[1].split(".")))
    if version < (1, 5):
        raise ValueError(f"Java 1.5 or greater is required at {java}")
    print(f"SUCCESS: Required Java '{match[1]}' found at '{java}'.")


def runtime_files(root):
    for subtree in RUNTIME_DIRS:
        top = root / subtree
        if top.is_symlink():
            continue
        for directory, dirs, files in os.walk(top):
            dirs[:] = sorted(name for name in dirs if not name.startswith("."))
            for name in sorted(files):
                if not name.startswith("."):
                    yield Path(directory) / name


def changes(root, values):
    selected = {root / name for name in TEMPLATES}
    default = DEFAULT_PERL.encode()
    interpreter = values["perl"].encode()
    candidates = selected | set(runtime_files(root)) if interpreter != default else selected
    for path in sorted(candidates):
        if path.is_symlink() or path.resolve() != path:
            if path in selected:
                raise ValueError(f"Expected a local configuration template at {path.relative_to(root)}")
            continue
        if not path.is_file():
            continue
        before = path.read_bytes()
        data = before
        if path in selected:
            data = TOKEN.sub(lambda match: values.get(match[1].decode(), match[0].decode()).encode(), data)
        if interpreter != default and default in data and b"\0" not in data:
            data = b"".join(line.replace(default, interpreter, 1) for line in data.splitlines(keepends=True))
        if data != before:
            yield path, data, stat.S_IMODE(path.stat().st_mode)


def web_link(values, default_webroot):
    if values["webroot"] != default_webroot:
        return None
    link = Path.home() / "public_html/CTI"
    target = Path(values["ctihome"])
    if link.is_symlink() and link.resolve() == target.resolve():
        return None
    if link.is_symlink() or link.exists():
        raise ValueError(f"A different file or link already exists at {link}")
    return link, target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    root = Path.cwd().resolve()
    try:
        if not all((root / path).is_file() for path in ("conf/default.conf", "lib/CTI_global.env", "dtm/conf/dTM_conf.xml")):
            raise ValueError("Run configure.py from the root of a legacy deployment copy")
        user = pwd.getpwuid(os.getuid()).pw_name
        default_webroot = f"~{user}/CTI"
        values = answers(root, user, default_webroot)
        print("\nChecking ...")
        check_tools(values)
        link = web_link(values, default_webroot)
        edits = list(changes(root, values))
        for path, data, mode in edits:
            atomic_write(path, data, mode=mode)
            print(f"Updated {path.relative_to(root)}")
        if link:
            destination, target = link
            destination.parent.mkdir(exist_ok=True)
            destination.symlink_to(target, target_is_directory=True)
            print(f"Created {destination}")
        print(f"Edit {values['ctihome']}/dtm/conf/dTM_conf.xml to define your pools and test hosts.")
        if values["webroot"] != default_webroot:
            print("Set up your web server to serve the CTI CGI and PHP paths.")
    except (OSError, ValueError, EOFError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc or 'Configuration input ended before all answers were supplied.'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
