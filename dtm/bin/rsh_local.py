#!/usr/bin/env python3
"""Run local Classic dTM remote commands without SSH on a single-host pool."""

import os
import socket
import sys


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        print("Usage: rsh_local.py host command [argument ...]", file=sys.stderr)
        return 2
    host, *command = args
    local = {socket.gethostname(), socket.getfqdn(), "localhost", "127.0.0.1"}
    if host not in local:
        print(f"rsh_local.py: remote host is not local: {host}", file=sys.stderr)
        return 255
    if not command[0] or not os.path.isabs(command[0]):
        print("rsh_local.py: command must be an absolute path", file=sys.stderr)
        return 2
    try:
        os.execvp(command[0], command)
    except OSError as error:
        print(f"rsh_local.py: cannot execute {command[0]}: {error.strerror}", file=sys.stderr)
        return 127 if isinstance(error, FileNotFoundError) else 126


if __name__ == "__main__":
    raise SystemExit(main())
