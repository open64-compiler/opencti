# SPDX-License-Identifier: GPL-2.0-or-later
"""Classic post-run hooks for a completed unit's private workspace."""

import argparse
from contextlib import ExitStack, contextmanager
import gzip
import os
from pathlib import Path
import shutil
import stat
import sys
from uuid import uuid4


@contextmanager
def directory(path, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def boundary(fd):
    if sys.platform == "linux":
        # st_dev alone cannot distinguish a nested bind mount on the same filesystem.
        with open(f"/proc/self/fdinfo/{fd}") as info:
            for line in info:
                if line.startswith("mnt_id:"):
                    return line.split()[1]
        raise ValueError("Cannot determine the workspace mount")
    return os.fstat(fd).st_dev


def entry(parent, name):
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


@contextmanager
def child_directory(parent, name, scope):
    info = entry(parent, name)
    if info is None or not stat.S_ISDIR(info.st_mode):
        yield None
        return
    with directory(name, parent) as fd:
        yield fd if boundary(fd) == scope else None


@contextmanager
def workspace(unit, requested, run_root):
    requested = requested.absolute()
    if not unit.parts or unit.is_absolute() or ".." in unit.parts:
        raise ValueError("Expected a relative Classic unit name")
    if requested == Path(requested.anchor) or ".." in requested.parts:
        raise ValueError("Expected a unit workspace directory")
    if run_root is None:
        with directory(requested.parent.resolve(strict=True)) as parent:
            with directory(requested.name, parent) as fd:
                yield fd, boundary(fd), None
        return

    if requested != run_root / unit or run_root == Path(run_root.anchor):
        raise ValueError("Unit workspace must be TEST_WORK_DIR/<unit>")
    with ExitStack() as opened:
        root = opened.enter_context(directory(run_root.resolve(strict=True)))
        scope = boundary(root)
        fd = root
        for part in unit.parts:
            fd = opened.enter_context(directory(part, fd))
            if boundary(fd) != scope:
                raise ValueError("Unit workspace crosses a nested mount")
        yield fd, scope, root


@contextmanager
def regular_file(parent, name, scope):
    noted = entry(parent, name)
    if noted is None or not stat.S_ISREG(noted.st_mode) or noted.st_nlink != 1:
        yield None
        return
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(fd)
        yield stream if actual == noted and boundary(fd) == scope else None


def passing_results(results, unit_name):
    seen = set()
    unit_result = False
    for line in results:
        fields = line.rstrip(b"\r\n").removeprefix(b"UNIT ").rsplit(maxsplit=1)
        if len(fields) != 2:
            return None
        test, result = fields
        if (test != unit_name and not test.startswith(unit_name + b"/")) or result != b"SuccessExec":
            return None
        if line.startswith(b"UNIT "):
            if test != unit_name:
                return None
            unit_result = True
        seen.add(test)
    return (seen, unit_result) if seen else None


def passed(unit, fd, scope, run_root, root, messages):
    name = unit.name + ".result"
    marker_exists = entry(fd, name) is not None
    if marker_exists:
        with regular_file(fd, name, scope) as marker:
            if marker is None or marker.read(14) not in {b"SuccessExec", b"SuccessExec\n", b"SuccessExec\r\n"}:
                return False
    if not messages:
        return marker_exists
    path = Path(messages).absolute()
    prefix, _, task = path.name.partition(".")
    if root is None or path.parent != run_root / "TMmsgs" or prefix != "result" or not task:
        return False
    with ExitStack() as opened:
        msgdir = opened.enter_context(child_directory(root, "TMmsgs", scope))
        if msgdir is None:
            return False

        # Classic writes verdicts in worker scratch but keeps the enumeration
        # and scheduler cancellation marker in the original campaign.
        message_dirs = [(msgdir, scope)]
        configured_saved = os.environ.get("SAVED_TEST_WORK_DIR")
        saved = Path(configured_saved).absolute() if configured_saved else run_root
        if saved != run_root:
            if saved == Path(saved.anchor):
                return False
            try:
                saved_root = opened.enter_context(directory(saved.resolve(strict=True)))
            except FileNotFoundError:
                return False
            saved_scope = boundary(saved_root)
            saved_messages = opened.enter_context(child_directory(saved_root, "TMmsgs", saved_scope))
            if saved_messages is None:
                return False
            message_dirs.append((saved_messages, saved_scope))

        cancel = f"dtm_cancel.{task}"
        if any(entry(messages_fd, cancel) is not None for messages_fd, _ in message_dirs):
            return False
        unit_name = os.fsencode(str(unit))
        with regular_file(msgdir, path.name, scope) as results:
            if results is None:
                return False
            outcome = passing_results(results, unit_name)
        if outcome is None:
            return False
        seen, unit_result = outcome
        # Only an explicit whole-unit pass is sufficient without an enumeration.
        complete = unit_result or (marker_exists and seen == {unit_name})
        enum_name = f"enumfile.{task}"
        for messages_fd, messages_scope in message_dirs:
            if entry(messages_fd, enum_name) is None:
                continue
            with regular_file(messages_fd, enum_name, messages_scope) as enumeration:
                if enumeration is None:
                    return False
                expected = {line.rstrip(b"\r\n") for line in enumeration if line.strip()}
            if not expected:
                return False
            if unit_result:
                if any(test != unit_name and not test.startswith(unit_name + b"/") for test in expected):
                    return False
            elif not expected <= seen:
                return False
            complete = True
        return complete and all(entry(messages_fd, cancel) is None for messages_fd, _ in message_dirs)


def same_entry(parent, name, fd):
    current = entry(parent, name)
    return current is not None and os.path.samestat(current, os.fstat(fd))


def unlink_current(parent, name, stream):
    if not same_entry(parent, name, stream.fileno()):
        raise ValueError(f"Workspace entry changed: {name!r}")
    os.unlink(name, dir_fd=parent)


def core_name(name):
    return name == "core" or name.startswith("core.") or name.endswith(".core")


def prune_flow(parent, name, scope):
    if core_name(name):
        return
    with child_directory(parent, name, scope) as child:
        if child is not None:
            for nested in os.listdir(child):
                prune_flow(child, nested, scope)
            if not os.listdir(child) and same_entry(parent, name, child):
                os.rmdir(name, dir_fd=parent)
            return
    with regular_file(parent, name, scope) as stream:
        if stream is not None:
            unlink_current(parent, name, stream)


def cleanup_flow(parent, scope):
    with child_directory(parent, "run", scope) as run:
        if run is None:
            return
        with child_directory(run, "00000001", scope) as saved:
            if saved is None:
                return
            names = sorted(name for name in os.listdir(run) if name.startswith("flow.data"))
            with ExitStack() as opened:
                profiles = []
                for name in names:
                    source = opened.enter_context(regular_file(run, name, scope))
                    if source is None or entry(saved, name) is not None:
                        return
                    profiles.append((name, source))
                if not profiles:
                    # A retry may have already moved the profile to the retained run.
                    for name in os.listdir(saved):
                        if name.startswith("flow.data"):
                            with regular_file(saved, name, scope) as profile:
                                if profile is not None:
                                    break
                    else:
                        return
                for name, source in profiles:
                    os.link(name, name, src_dir_fd=run, dst_dir_fd=saved, follow_symlinks=False)
                    if not same_entry(saved, name, source.fileno()):
                        raise ValueError(f"Profile changed before publication: {name!r}")
                    unlink_current(run, name, source)
                    if os.fstat(source.fileno()).st_nlink == 1:
                        os.fchmod(source.fileno(), 0o644)
            for name in os.listdir(run):
                if name != "00000001" and not name.startswith("."):
                    prune_flow(run, name, scope)


def cleanup_objects(parent, scope, suffixes, fix_permissions=False, unit_root=True):
    if fix_permissions:
        info = os.fstat(parent)
        os.fchmod(parent, stat.S_IMODE(info.st_mode) | stat.S_IRWXG)
    for name in os.listdir(parent):
        fix_child = fix_permissions or (unit_root and name == "run")
        if not suffixes and not fix_child:
            continue
        with child_directory(parent, name, scope) as child:
            if child is not None:
                cleanup_objects(child, scope, suffixes, fix_child, unit_root=False)
                continue
        if suffixes and name.endswith(suffixes):
            with regular_file(parent, name, scope) as stream:
                if stream is not None:
                    unlink_current(parent, name, stream)


def compress(parent, scope):
    for name in ("all.s", "all.list"):
        dest = name + ".gz"
        if entry(parent, dest) is not None:
            continue
        with regular_file(parent, name, scope) as source:
            if source is None:
                continue
            info = os.fstat(source.fileno())
            temporary = f".cti-gzip-{uuid4().hex}"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as output:
                    with gzip.GzipFile(filename=name, mode="wb", fileobj=output, mtime=int(info.st_mtime) & 0xffffffff) as zipped:
                        shutil.copyfileobj(source, zipped)
                    output.flush()
                    os.fchmod(fd, stat.S_IMODE(info.st_mode) & 0o777)
                    os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))
                current = os.fstat(source.fileno())
                if (current.st_mtime_ns, current.st_ctime_ns, current.st_size) != (
                    info.st_mtime_ns, info.st_ctime_ns, info.st_size
                ):
                    raise ValueError(f"Artifact changed during compression: {name!r}")
                if not same_entry(parent, name, source.fileno()):
                    raise ValueError(f"Artifact replaced during compression: {name!r}")
                os.link(temporary, dest, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                unlink_current(parent, name, source)
            finally:
                os.unlink(temporary, dir_fd=parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("flow", "objects", "compress"))
    parser.add_argument("unit", type=Path)
    parser.add_argument("workdir")
    parser.add_argument("output", nargs="?")  # Classic supplies a hook log path; these hooks use stdout/stderr.
    args = parser.parse_args(argv)
    if not args.workdir:
        parser.error("Expected a unit workspace directory")
    workdir = Path(args.workdir)
    configured_root = os.environ.get("TEST_WORK_DIR")
    run_root = Path(configured_root).absolute() if configured_root else None
    try:
        with workspace(args.unit, workdir, run_root) as (fd, scope, root):
            if not passed(args.unit, fd, scope, run_root, root, os.environ.get("CTI_MSGS_FILE")):
                return 0
            if args.action == "flow":
                cleanup_flow(fd, scope)
            elif args.action == "compress":
                compress(fd, scope)
            elif os.environ.get("REAL_HARDWARE_REMOVE_DOTOS", "").lower() == "true":
                suffixes = ()
                if os.environ.get("CLEAN", "").lower() == "false":
                    suffixes = (".o",) if os.environ.get("CTI_SAVE_MODS", "").lower() == "true" else (".o", ".mod")
                cleanup_objects(fd, scope, suffixes)
    except FileNotFoundError as error:
        # A successful Classic application driver can remove its whole unit before the post-run hook.
        if workdir.exists():
            parser.exit(1, f"{args.action}: {error}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{args.action}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
