#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Create a private Classic alternate-comparison workspace."""
import argparse
from pathlib import Path
import shutil
import stat
import sys


def stage(source, destination):
    root = source.resolve(strict=True)
    destination.mkdir(mode=0o700)
    replay = destination.resolve(strict=True).parent

    def copy_tree(folder, target, ancestors, top=False):
        physical = folder.resolve(strict=True)
        ancestors = ancestors | {physical}
        for item in folder.iterdir():
            if top and item.name.startswith((".cti-compare.", ".cti-compare-work.")):
                continue
            copy = target / item.name
            if item.is_dir():
                resolved = item.resolve(strict=True)
                if resolved in ancestors or resolved == replay or replay in resolved.parents:
                    continue
                if item.is_symlink() and root not in resolved.parents:
                    continue
                copy.mkdir(mode=0o700)
                copy_tree(item, copy, ancestors)
            elif item.is_file():
                mode = stat.S_IMODE(item.stat().st_mode)
                with item.open("rb") as original, copy.open("xb") as output:
                    shutil.copyfileobj(original, output)
                copy.chmod(0o600 | (mode & 0o111))

    copy_tree(root, destination, set(), top=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        stage(args.source, args.destination)
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"Cannot stage Classic comparison workspace: {error}\n")


if __name__ == "__main__":
    main()
