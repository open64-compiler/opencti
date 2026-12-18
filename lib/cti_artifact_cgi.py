"""Serve text artifacts from explicitly deployed legacy dashboard directories."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from html import escape
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
from urllib.parse import parse_qsl, urlencode

MAX_BYTES = 8 * 1024 * 1024
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
VARIABLE = re.compile(r"\${([A-Za-z_]\w*)}|\$([A-Za-z_]\w*)")
SETTING = re.compile(r"([A-Za-z_]\w*)=(.*)")
EVENT = re.compile(r"(?:Adding|Launching|Completed|New group)( [0-9]+:)")
VIEWS = {
    "file": ("show files", "file"),
    "build": ("Build log", "file"),
    "triage": ("show log files", "log"),
    "options": ("Display option file", "file"),
}


def opened(stack, name, flags, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


@contextmanager
def artifact_fd(path, roots, *, resolve_links=False):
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


def read_artifact_bytes(path, roots):
    with artifact_fd(path, roots) as (fd, info):
        if info.st_size > MAX_BYTES:
            raise OverflowError
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise OverflowError
        if len(data) != info.st_size:
            raise OSError("Artifact changed while it was being read")
        return data, info


@contextmanager
def artifact_lines(path, roots, encoding):
    """Stream a trusted local diagnostic without increasing the web view limit."""
    with artifact_fd(path, roots, resolve_links=True) as (fd, _):
        with os.fdopen(os.dup(fd), "r", encoding=encoding, errors="replace", newline="") as stream:
            yield stream


def read_artifact(path, roots):
    data, info = read_artifact_bytes(path, roots)
    return data.decode("utf-8", errors="replace"), info


def request_options():
    query = os.environ.get("QUERY_STRING", "")
    if len(query) > 8192:
        raise ValueError
    method = os.environ.get("REQUEST_METHOD", "GET")
    if method == "POST":
        content_type = os.environ.get("CONTENT_TYPE", "").partition(";")[0]
        count = int(os.environ.get("CONTENT_LENGTH", ""))
        if content_type != "application/x-www-form-urlencoded" or not 0 <= count <= 8192:
            raise ValueError
        query = sys.stdin.buffer.read(count).decode("ascii")
    elif method != "GET":
        raise NotImplementedError
    pairs = parse_qsl(query, max_num_fields=16)
    options = dict(pairs)
    if len(pairs) != len(options):
        raise ValueError
    return options


def roots_from_env():
    configured = [Path(item) for item in os.environ.get("CTI_LEGACY_ARTIFACT_ROOTS", "").split(os.pathsep) if item]
    if any(not root.is_absolute() or root == Path(root.anchor) or ".." in root.parts for root in configured):
        raise PermissionError
    return configured


def log_line(line, options):
    event = EVENT.search(line)
    if not event:
        return escape(line)
    start, end = event.span(1)
    query = urlencode({**options, "fi": event[1]})
    return f'{escape(line[:start])}<a href="?{escape(query)}">{escape(event[1])}</a>{escape(line[end:])}'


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


def display(kind, options):
    _, parameter = VIEWS[kind]
    if kind == "file" and options.get("customize"):
        return ('<h2>List of customizable options</h2><dl><dt>file</dt><dd>Absolute path under a configured artifact root.</dd>'
                '<dt>fi</dt><dd>Keep lines matching a basic regular expression.</dd><dt>last</dt><dd>Number of matching lines or all.</dd>'
                '<dt>refresh</dt><dd>Reload interval in seconds, or 0 to disable.</dd></dl>'), ""
    path = Path(options.get(parameter, ""))
    if not options.get(parameter) or "\0" in str(path):
        raise ValueError
    if kind == "options":
        view = options.get("view", "")
        if view and view != "None" and path.is_relative_to("/view"):
            raise NotImplementedError("Open a local copy of this options file from a configured artifact root.")
    roots = roots_from_env()
    try:
        text, info = read_artifact(path, roots)
    except FileNotFoundError:
        if " " not in str(path):
            raise
        # Old CGI links could include a raw plus sign in the filename.
        path = Path(str(path).replace(" ", "+"))
        text, info = read_artifact(path, roots)
    heading = (f"<h2>{escape(str(path))}</h2><p>{stat.filemode(info.st_mode)} · {info.st_size} bytes · "
               f"{datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()}</p>")
    refresh = ""
    if kind == "file":
        filter_text = options.get("fi", "")
        if filter_text:
            result = subprocess.run(["/usr/bin/grep", "-a", "-e", filter_text], input=text.encode("utf-8"),
                                    capture_output=True, timeout=3)
            if result.returncode not in (0, 1):
                raise ValueError("Invalid filter")
            text = result.stdout.decode("utf-8")
        lines = text.splitlines(keepends=True)
        requested = options.get("last", "all")
        if requested != "all":
            last = int(requested)
            if last < 0:
                raise ValueError
            lines = lines[-last:] if last else []
        text_html = "".join(log_line(line, options) for line in lines)
        seconds = int(options.get("refresh", "300"))
        if not 0 <= seconds <= 86400:
            raise ValueError
        if seconds:
            refresh = f'<meta http-equiv="refresh" content="{seconds}">'
        suffix = '<a id="end"></a><p><a href="?customize=1">Customizable options</a></p>'
    elif kind == "options":
        variables = {key: os.environ[key] for key in ("CTI_HOME", "CTI_GROUPS") if key in os.environ}
        text_html = "".join(option_lines(path, text, roots, variables, (path,), [MAX_BYTES, 64]))
        suffix = ""
    else:
        text_html = escape(text)
        suffix = ""
    return f"{heading}<pre><code>{text_html}</code></pre>{suffix}", refresh


def main(kind):
    title, _ = VIEWS[kind]
    refresh = ""
    try:
        body, refresh = display(kind, request_options())
        status = None
    except (UnicodeError, ValueError, subprocess.TimeoutExpired):
        status, body = "400 Bad Request", "<p>Invalid artifact-viewer options.</p>"
    except NotImplementedError as exc:
        if str(exc):
            status, body = "501 Not Implemented", f"<p>{escape(str(exc))}</p>"
        else:
            status, body = "405 Method Not Allowed", "<p>Use a GET request or a URL-encoded POST.</p>"
    except OverflowError:
        status, body = "413 Content Too Large", "<p>This artifact exceeds the 8 MiB viewer limit.</p>"
    except FileNotFoundError:
        status, body = "404 Not Found", "<p>Artifact unavailable.</p>"
    except OSError:
        status, body = "403 Forbidden", "<p>Artifact unavailable.</p>"
    if status:
        print(f"Status: {status}")
    print("Content-Type: text/html; charset=utf-8\nCache-Control: no-store\n")
    print(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
          f'<link rel="stylesheet" href="../css/homepages-v5.css">{refresh}</head><body>{body}</body></html>')
