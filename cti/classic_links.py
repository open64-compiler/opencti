"""Generate native dashboard links for Classic producers without exposing file paths."""

from hashlib import sha256
import json
import os
import re
import sys
from urllib.parse import urlencode, urlsplit

BUILD_FILES = {"harness": "docVarGdbTest.err", "report": "report"}


def file_key(role, path, parent="", digest=""):
    # Preserve existing bookmark identities. Build pairs use the logical unit,
    # so a worker and the dashboard can stage the files in different directories.
    value = [role, path, parent, digest]
    return sha256((json.dumps(value, indent=2, ensure_ascii=True) + "\n").encode()).hexdigest()


def file_link(schedule, key):
    return "/classic-file?" + urlencode({"schedule": schedule, "file": key})


def producer_urls(base, schedule, role, value):
    parsed = urlsplit(base)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", schedule)
            or re.search(r"""[\s<>"'\\&\x00-\x1f]""", base) or role not in ("log", "build") or not value):
        raise ValueError("Invalid native dashboard link configuration")
    parsed.port
    return [base.rstrip("/") + file_link(schedule, file_key(kind, value))
            for kind in (BUILD_FILES if role == "build" else ["log"])]


if __name__ == "__main__":
    try:
        for url in producer_urls(os.environ["OPENCTI_NATIVE_URL"], os.environ["OPENCTI_SCHEDULE"], *sys.argv[1:]):
            print(url)
    except (KeyError, TypeError, ValueError):
        sys.exit("Check OPENCTI_NATIVE_URL and OPENCTI_SCHEDULE.")
