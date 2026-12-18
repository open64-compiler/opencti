#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Original Classic implementation copyright (C) 2011 Hewlett-Packard Development Company, L.P.
"""Sweep aged host scratch while preserving Classic dTM workspaces."""

import argparse
from contextlib import ExitStack, contextmanager
import errno
import os
from pathlib import Path
import stat
import sys
import time
from uuid import uuid4


ERROR_LOG = ".ctitmpcleanerr"
MARKER = ".ctitmpcleanmarker"
REPORTS = {ERROR_LOG, MARKER}
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
CHANGED_PATH = {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}
DAY_NS = 86_400 * 1_000_000_000


def open_directory(path):
    """Open a resolved directory without following a newly inserted symlink."""
    fd = os.open(path.anchor, DIRECTORY_FLAGS)
    try:
        for name in path.parts[1:]:
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
    except OSError:
        os.close(fd)
        raise
    return fd


def inside_dtm(path):
    for ancestor in (path, *path.parents):
        if ancestor.name.lower() != "dtm":
            continue
        try:
            # A case-insensitive volume can resolve "dtm" to the "dTM" entry.
            if os.path.samestat(ancestor.lstat(), ancestor.with_name("dTM").lstat()):
                return True
        except FileNotFoundError:
            pass
    return False


@contextmanager
def reserve_report(root_fd):
    temporary = ".ctitmpclean-report." + uuid4().hex
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=root_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as stream:
            yield temporary, stream
    finally:
        try:
            os.unlink(temporary, dir_fd=root_fd)
        except FileNotFoundError:
            pass


def clean(directory, cutoff, *, dry_run, trace):
    if directory.is_symlink() or not directory.is_dir() or "dTM" in directory.parts:
        return True
    path = directory.resolve(strict=True)
    if inside_dtm(path):
        return True
    if path == path.parent:
        raise ValueError(f"refusing to sweep the filesystem root: {directory}")

    root_fd = open_directory(path)
    errors = []

    def sweep(fd, prefix):
        for name in sorted(os.listdir(fd)):
            if prefix == "." and name in REPORTS:
                continue
            relative = f"{prefix}/{name}"
            try:
                original = os.stat(name, dir_fd=fd, follow_symlinks=False)
                is_dir = stat.S_ISDIR(original.st_mode)
                is_link = stat.S_ISLNK(original.st_mode)
                if name == "dTM" and (is_dir or is_link):
                    continue
                if is_dir:
                    child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
                    try:
                        if not os.path.samestat(original, os.fstat(child)):
                            continue
                        sweep(child, relative)
                    finally:
                        os.close(child)
                if not (is_dir or is_link or stat.S_ISREG(original.st_mode)):
                    continue
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                # The sweep itself can change a directory's mtime by removing children.
                mtime = original.st_mtime_ns if is_dir else current.st_mtime_ns
                if mtime > cutoff or not os.path.samestat(original, current):
                    continue
                command = "rmdir" if is_dir else "rm -f"
                if dry_run or trace:
                    print(f"{command} -- {relative}", file=sys.stdout if dry_run else sys.stderr)
                if not dry_run:
                    if is_dir:
                        os.rmdir(name, dir_fd=fd)
                    else:
                        os.unlink(name, dir_fd=fd)
            except OSError as error:
                if error.errno not in CHANGED_PATH | {errno.ENOTEMPTY, errno.EEXIST}:
                    errors.append(f"{relative}: {error.strerror}\n")

    try:
        with ExitStack() as reports:
            if not dry_run:
                for name in REPORTS:
                    try:
                        existing = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISDIR(existing.st_mode):
                        raise ValueError(f"report path is a directory: {path / name}")
                # Reserve both reports and establish access to their destinations
                # before any removal. The completion marker is absent during a sweep.
                error_name, error_log = reports.enter_context(reserve_report(root_fd))
                marker_name, completion = reports.enter_context(reserve_report(root_fd))
                os.replace(error_name, ERROR_LOG, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                try:
                    os.unlink(MARKER, dir_fd=root_fd)
                except FileNotFoundError:
                    pass
            if trace:
                print(f"Scanning {path}", file=sys.stderr)
            sweep(root_fd, ".")
            report = "".join(errors)
            marker = f"cleaned at: {time.strftime('%a %b %d %H:%M:%S %Z %Y')}\n"
            if dry_run:
                print(f"Contents of {directory / (ERROR_LOG + '.dryrun')}:")
                print(report, end="")
                print(f"Contents of {directory / (MARKER + '.dryrun')}:")
                print(marker, end="")
            else:
                error_log.write(report)
                error_log.flush()
                if not errors:
                    completion.write(marker)
                    completion.flush()
                    os.replace(marker_name, MARKER, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            return not errors
    finally:
        os.close(root_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("-cleandir", metavar="DIR", help="sweep one literal directory (default: /tmp and /var/tmp)")
    parser.add_argument("-cutoff", type=int, default=7, help="minimum number of completed days (default: 7)")
    parser.add_argument("-dryrun", action="store_true", help="preview cleanup without changing files")
    parser.add_argument("-xmode", action="store_true", help="trace cleanup actions")
    args = parser.parse_args()
    if args.cleandir == "":
        parser.error("-cleandir must name a directory")
    if args.cutoff < 0:
        parser.error("-cutoff must be nonnegative")

    # The old find -mtime +N comparison uses completed 24-hour periods.
    cutoff = time.time_ns() - (args.cutoff + 1) * DAY_NS
    roots = (Path(args.cleandir),) if args.cleandir is not None else (Path("/tmp"), Path("/var/tmp"))
    status = 0
    for root in roots:
        try:
            if not clean(root, cutoff, dry_run=args.dryrun, trace=args.xmode):
                status = 1
        except (OSError, ValueError, RuntimeError) as error:
            print(f"{parser.prog}: {root}: {error}", file=sys.stderr)
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
