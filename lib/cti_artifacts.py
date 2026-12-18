"""Bounded, read-only access to registered text artifacts and literal options."""

from contextlib import ExitStack, contextmanager
from html import escape
import os
from pathlib import Path
import re
import shlex
import stat

MAX_BYTES = 8 * 1024 * 1024
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
VARIABLE = re.compile(r"\${([A-Za-z_]\w*)}|\$([A-Za-z_]\w*)")
SETTING = re.compile(r"([A-Za-z_]\w*)=(.*)")


def opened(stack, name, flags, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


@contextmanager
def artifact_fd(path, roots, *, resolve_links=False, workspace=None):
    if not path.is_absolute() or ".." in path.parts:
        raise PermissionError
    for configured in roots:
        if not path.is_relative_to(configured) or path == configured:
            continue
        root = configured.resolve(strict=True)
        if root == Path(root.anchor):
            raise PermissionError
        if resolve_links:
            # The local cache updater can consume a saved diagnostic link.
            # Open its in-workspace target through the same no-follow walk.
            try:
                requested = path.resolve(strict=True).relative_to(root)
                # An administrator can register a parent of several runs. A
                # saved diagnostic must stay in its own run, even in that case.
                if workspace is not None:
                    (configured / requested).relative_to(workspace)
            except (RuntimeError, ValueError) as error:
                raise PermissionError("Invalid or out-of-workspace diagnostic link") from error
        else:
            requested = path.relative_to(configured)
        # Walk using directory descriptors so a concurrent pathname change cannot redirect the read.
        with ExitStack() as cleanup:
            directory = opened(cleanup, root.anchor, DIRECTORY)
            for component in (*root.parts[1:], *requested.parts[:-1]):
                directory = opened(cleanup, component, DIRECTORY, directory)
            fd = opened(cleanup, requested.name, FILE, directory)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError
            yield fd, info
            after = os.fstat(fd)
            if info.st_mtime_ns != after.st_mtime_ns or info.st_ctime_ns != after.st_ctime_ns:
                raise OSError("Artifact changed while it was being read")
            return
    raise PermissionError


def read_artifact_bytes(path, roots, *, limit=MAX_BYTES):
    with artifact_fd(path, roots) as (fd, info):
        if info.st_size > limit:
            raise OverflowError
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise OverflowError
        if len(data) != info.st_size:
            raise OSError("Artifact changed while it was being read")
        return data, info


@contextmanager
def artifact_lines(path, roots, encoding, *, workspace=None):
    """Stream a trusted local diagnostic without increasing the web view limit."""
    with artifact_fd(path, roots, resolve_links=True, workspace=workspace) as (fd, _):
        with os.fdopen(os.dup(fd), "r", encoding=encoding, errors="replace", newline="") as stream:
            yield stream


def read_artifact(path, roots):
    data, info = read_artifact_bytes(path, roots)
    return data.decode("utf-8", errors="replace"), info


def literal(value, variables):
    expanded = VARIABLE.sub(lambda match: variables.get(match[1] or match[2], match[0]), value)
    if any(character in expanded for character in "$`\0"):
        raise ValueError
    return expanded


def option_lines(path, text, roots, variables, ancestors, budget, render=escape):
    budget[0] -= len(text.encode("utf-8"))
    result = []
    for line in text.splitlines(keepends=True):
        result.append(render(line))
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            continue
        if words and words[0] in (".", "source"):
            if len(ancestors) >= 12 or min(budget) <= 0:
                result.append("\n[Include expansion limit reached]\n")
                break
            budget[1] -= 1
            try:
                if len(words) != 2:
                    raise ValueError
                child = path.parent / literal(words[1], variables)
                if child in ancestors:
                    result.append(f"\n[Include cycle: {render(str(child))}]\n")
                    continue
                data, _ = read_artifact(child, roots)
                if len(data.encode("utf-8")) > budget[0]:
                    raise OverflowError
            except (OSError, ValueError, OverflowError):
                result.append("\n[Include unavailable or requires shell evaluation]\n")
            else:
                result.append(f"\n[Include: {render(str(child))}]\n")
                result.extend(option_lines(child, data, roots, variables, (*ancestors, child), budget, render))
        else:
            if words[:1] == ["export"]:
                words = words[1:]
            assignments = [SETTING.fullmatch(word) for word in words]
            if assignments and all(assignments):
                for assignment in assignments:
                    try:
                        variables[assignment[1]] = literal(assignment[2], variables)
                    except ValueError:
                        variables.pop(assignment[1], None)
    return result
