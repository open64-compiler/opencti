"""Validation shared by SSH execution providers."""

import re

SSH_NAME = r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*"
SSH = re.compile(rf"(?:{SSH_NAME}|ssh://{SSH_NAME}(?::([0-9]{{1,5}}))?)")


def valid_host(host):
    match = SSH.fullmatch(host) if isinstance(host, str) and len(host) <= 255 else None
    return match and (not match[1] or 1 <= int(match[1]) <= 65535)
