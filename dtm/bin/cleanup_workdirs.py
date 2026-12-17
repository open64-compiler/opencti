#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Clean expired scratch entries on a Classic dTM worker."""

import argparse
from pathlib import Path
import shutil
import stat
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", "-days", type=int, default=30)
    parser.add_argument("--keep", "-keep", help="basename of a keep list in each work directory")
    parser.add_argument("--remove", "-REMV", action="store_true")
    parser.add_argument("directories", nargs="+", type=Path)
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    if args.keep and (Path(args.keep).name != args.keep or args.keep in {".", ".."}):
        parser.error("--keep expects a filename in the work directory")
    cutoff = time.time() - args.days * 86_400
    try:
        root = None
        for directory in args.directories:
            if directory.is_absolute():
                root = directory
            elif root:
                directory = root / directory
            directory = directory.absolute()
            if directory == Path(directory.anchor) or directory.resolve() != directory:
                raise ValueError(f"Choose a real worker directory: {directory}")
            if not directory.is_dir():
                print(f"Warning: directory {directory} does not exist")
                continue
            kept = set()
            if args.keep:
                keep_file = directory / args.keep
                kept.add(args.keep)
                if not keep_file.is_file():
                    raise ValueError(f"Expected a regular keep file: {keep_file}")
                kept.update(word for line in keep_file.read_text(encoding="utf-8").splitlines()
                            for word in line.partition("#")[0].split())
            for child in sorted(directory.iterdir()):
                info = child.lstat()
                if child.name in kept or info.st_mtime > cutoff:
                    continue
                print(f"{'Removing' if args.remove else 'Would remove'} {child}")
                if args.remove:
                    if stat.S_ISDIR(info.st_mode):
                        shutil.rmtree(child)
                    else:
                        child.unlink()
    except (OSError, ValueError) as error:
        parser.exit(1, f"Classic dTM scratch cleanup failed: {error}\n")


if __name__ == "__main__":
    main()
