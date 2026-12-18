#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Run a Classic dTM remote command with literal arguments over SSH."""

import errno
import os
import re
import shlex
import shutil
import sys


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        print("Usage: rsh.py host command [argument ...]", file=sys.stderr)
        return 2
    host, *command = args
    if host.startswith("-") or not re.fullmatch(r"[a-zA-Z0-9_.@:%-]+", host):
        print(f"rsh.py: invalid SSH destination: {host}", file=sys.stderr)
        return 2
    if not command[0]:
        print("rsh.py: command is empty", file=sys.stderr)
        return 2

    # SSH sends a single command line to the worker's shell.
    remote = "exec " + shlex.join(command)
    client = os.environ.get("CTI_SSH") or "ssh"
    argv = [client, "-n", "--", host, remote]
    try:
        executable = shutil.which(client)
        if executable is None:
            os.execvp(client, argv)
        try:
            os.execv(executable, argv)
        except OSError as error:
            if error.errno != errno.ENOEXEC:
                raise
            # POSIX shell exec runs executable text files through the shell.
            os.execv("/bin/sh", ["/bin/sh", os.path.abspath(executable), *argv[1:]])
    except OSError as error:
        print(f"rsh.py: cannot execute {client}: {error.strerror}", file=sys.stderr)
        return 127 if isinstance(error, FileNotFoundError) else 126


if __name__ == "__main__":
    sys.exit(main())
