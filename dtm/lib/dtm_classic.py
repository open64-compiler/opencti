# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Configuration and messages for the Classic Java dTM scheduler."""

import os
from pathlib import Path, PurePosixPath
import pwd
import re
import shlex
import socket
import subprocess
import sys
import time
from xml.etree import ElementTree

GLOBAL_FILE = Path(__file__).with_name("DTM_global.env")
HANDOVER_RETRY_SECONDS = 180
HOST = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
TASK = re.compile(r"([1-9][0-9]*):([1-9][0-9]*):([^\s%]+)")


def user():
    return pwd.getpwuid(os.getuid()).pw_name


def field(value):
    text = str(value)
    if not text or any(ord(char) < 32 or char == "%" for char in text):
        raise ValueError("Invalid Classic dTM message field.")
    return text


def machine_name(value):
    if not HOST.fullmatch(value):
        raise ValueError(f"Invalid machine name: {value!r}")
    return value


def clean_info(value):
    return field(value.translate(str.maketrans("%:#;", "____")))


def task_identity(value):
    match = TASK.fullmatch(value)
    if match is None:
        raise ValueError("Expected a Classic task identity GROUP:TASK:UNIT.")
    group, task, unit = match.groups()
    path = PurePosixPath(unit)
    if path.is_absolute() or ".." in path.parts or path.as_posix() in {".", "/"}:
        raise ValueError("Expected a relative Classic test unit.")
    return group, task, unit


def classic_environment():
    env = dict(os.environ)
    if not GLOBAL_FILE.exists():
        return env
    for line in GLOBAL_FILE.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        name, sep, value = line.strip().partition("=")
        if sep and name in {"DTM_CONF", "DTM_JAVA_HOME", "DTM_JAVA_OPTIONS"}:
            env.setdefault(name, os.path.expandvars(value.strip('"')))
    return env


class ClassicConfig:
    def __init__(self, path=None):
        self.environment = classic_environment()
        self.path = Path(path or self.environment["DTM_CONF"]).absolute()
        self.tree = ElementTree.parse(self.path).getroot()
        self.server = self.tree.find("server")
        if self.server is None:
            raise ValueError("The Classic dTM configuration requires a server.")

    def setting(self, key, fallback=None):
        value = self.server.findtext(key, fallback)
        return value.strip() if value is not None else None

    def endpoint(self, host=None, background=False):
        server = machine_name(host or self.setting("host", ""))
        port = int(self.setting("auxport" if background else "port", "0"))
        if not 0 < port < 65536:
            raise ValueError("Classic dTM server port must be from 1 to 65535.")
        return server, port

    def work_directory(self, host):
        machine = next((item for item in self.tree.findall("machine") if item.findtext("host") == host), None)
        return (machine.findtext("workdir") if machine is not None else None) or self.setting("defworkdir", "/tmp/dTM")

    def java(self):
        java_home = self.environment.get("DTM_JAVA_HOME")
        executable = str(Path(java_home) / "bin/java") if java_home and "{CONFIGURE_" not in java_home else "java"
        return [executable, *shlex.split(self.environment.get("DTM_JAVA_OPTIONS", "")),
                "-cp", str(Path(self.setting("dtmhome")) / "lib")]


def exchange(endpoint, command, *arguments, timeout=30, first_line=False, connect_retries=0):
    """Send one scheduler command, optionally retrying connection failures during handover."""
    line = "%".join([command, *(field(arg) for arg in arguments)]) + "\n"
    for remaining in range(connect_retries, -1, -1):
        try:
            connection = socket.create_connection(endpoint, timeout=10)
            break
        except OSError as error:
            if remaining == 0:
                raise
            print(f"Cannot connect to dTM at {endpoint[0]}:{endpoint[1]} ({error}). "
                  f"Retrying in {HANDOVER_RETRY_SECONDS} seconds.", file=sys.stderr)
            time.sleep(HANDOVER_RETRY_SECONDS)

    # After connecting, the scheduler may receive a request even if the response is lost.
    with connection:
        connection.settimeout(timeout)
        connection.sendall(line.encode("utf-8"))
        connection.shutdown(socket.SHUT_WR)
        with connection.makefile("rb") as stream:
            read = stream.readline if first_line or command == "GETLOCK" else stream.read
            result = read(1024 * 1024 + 1)
    if len(result) > 1024 * 1024:
        raise ValueError("The Classic scheduler response exceeded one MiB.")
    return result.decode("utf-8", errors="replace").rstrip("\r\n\0").replace("\0", "\n")


def running(endpoint):
    try:
        with socket.create_connection(endpoint, timeout=3):
            return True
    except OSError:
        return False


def wait_server(endpoint, expected, timeout=60):
    deadline = time.monotonic() + timeout
    while running(endpoint) != expected:
        if time.monotonic() >= deadline:
            raise TimeoutError("The Classic dTM server did not reach the requested state.")
        time.sleep(1)


def start_server(config, endpoint):
    host, _ = endpoint
    if host.split(".")[0] != socket.gethostname().split(".")[0] or user() != config.setting("admin"):
        raise ValueError("Run startup as the configured dTM administrator on the configured host.")
    if "CLEARCASE_ROOT" in os.environ:
        raise ValueError("Start the Classic scheduler outside the ClearCase view.")
    if running(endpoint):
        raise ValueError("The Classic dTM server is already listening.")
    from dtm_logs import configured_logs, recycle
    logs = configured_logs(config.path)
    for path in logs:
        recycle(path, 0, backups=10)
    log, error = logs
    with log.open("ab") as stdout, error.open("ab") as stderr:
        subprocess.Popen([*config.java(), "dTMServer", f"-config={config.path}"],
                         stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
    wait_server(endpoint, True)
