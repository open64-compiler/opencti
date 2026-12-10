"""Shared metadata calculations for the legacy dashboard and cache utility."""

import argparse
import json
from pathlib import Path
import time

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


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
    args = parser.parse_args()
    result = week(args.epoch) if args.command == "week" else failure_codes(args.registry)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
