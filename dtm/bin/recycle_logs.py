#!/usr/bin/env python3
"""Rotate the configured dTM server logs when they exceed a byte threshold."""

import argparse
from pathlib import Path
import sys
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from dtm_logs import DEFAULT_BYTES, configured_logs, recycle
from dtm_classic import classic_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="the XML configuration used by the Java scheduler (defaults to DTM_CONF)")
    parser.add_argument("bytes", nargs="?", type=int, default=DEFAULT_BYTES, help="rotate logs larger than this value")
    args = parser.parse_args()
    if args.bytes < 1:
        parser.error("bytes must be positive")
    try:
        config = args.config or Path(classic_environment()["DTM_CONF"])
        for log in configured_logs(config):
            recycle(log, args.bytes)
    except (OSError, ValueError, KeyError, ParseError) as error:
        parser.exit(1, f"dTM log rotation failed: {error}\n")


if __name__ == "__main__":
    main()
