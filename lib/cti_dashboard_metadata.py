"""Shared metadata calculations for the legacy dashboard and cache utility."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import urlsplit

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
NAVIGATION_SCHEMA = "opencti.classic-navigation/v1"


class NavigationUnavailable(ValueError):
    """A configured index could not establish which service owns the report."""


def links_digest(links):
    return sha256(json.dumps(links, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate navigation field")
    return fields


def navigation_links(filename):
    """Use the same write barrier for the Python forms and the classic report/import."""
    try:
        with open(filename, "rb", opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Expected a regular navigation file")
            data = json.load(stream, object_pairs_hook=unique_fields)
        if not isinstance(data, dict) or data.get("schema") != NAVIGATION_SCHEMA:
            raise ValueError("Invalid navigation schema")
        links = data.get("links")
        if not isinstance(links, dict) or not links:
            raise ValueError("Missing navigation links")
        for key, url in links.items():
            if (not re.fullmatch("[0-9a-f]{64}", key) or not isinstance(url, str)
                    or not re.fullmatch(r"""https?://[^\s<>"'\\\x00-\x1f]+""", url)
                    or not urlsplit(url).hostname):
                raise ValueError("Invalid navigation entry")
        # Older v1 readers exported both registry links but no checksum.
        for section in ("options", "results"):
            key = sha256(f"registry\0{section}\0".encode()).hexdigest()
            if not links.get(key, "").endswith("/registries#" + section):
                raise ValueError("Incomplete navigation index")
        if "links_sha256" in data and data["links_sha256"] != links_digest(links):
            raise ValueError("Changed navigation links")
        return links
    except (OSError, ValueError, RecursionError) as exc:
        raise NavigationUnavailable("Report routing is unavailable. No Classic changes were made.") from exc


def week(epoch):
    headers, prior = [], {}
    offset = 0
    # The headers always show eight elapsed days, even around DST. Continue
    # the prior-date lookup if a transition skipped a weekday in that window.
    while offset < 8 or len(prior) < 7:
        date = time.localtime(epoch - offset * 86400)
        day = WEEKDAYS[date.tm_wday]
        if offset < 8:
            headers.append(f"{day} {MONTHS[date.tm_mon - 1]} {date.tm_mday}")
        prior.setdefault(day.lower(), f"{date.tm_mon:02d}/{date.tm_mday:02d}/{date.tm_year - 2000:02d}")
        offset += 1
    return {"headers": headers, "prior": prior}


def failure_codes(path):
    codes = {}
    with path.open("rb") as registry:
        for line in registry:
            if not line.strip() or line.lstrip().startswith(b"#"):
                continue
            columns = line.split(b"@", 2)
            label = columns[1] if len(columns) > 1 else b""
            words = label.split()
            if len(words) > 1:
                initials = [word[:1] for word in words if word[:1] == word[:1].upper()]
                code = b"".join(initials[:3])
            else:
                code = words[0][:3] if words else b""
            # Preserve arbitrary bytes in site-defined registries across the JSON pipe.
            codes[label.decode("latin-1")] = code.decode("latin-1")
    return codes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("week").add_argument("epoch", type=int)
    commands.add_parser("failure-codes").add_argument("registry", type=Path)
    commands.add_parser("navigation")
    args = parser.parse_args()
    if args.command == "navigation":
        try:
            result = navigation_links(os.environ.get("OPENCTI_NAVIGATION_FILE", ""))
        except NavigationUnavailable:
            result = None
    else:
        result = week(args.epoch) if args.command == "week" else failure_codes(args.registry)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
