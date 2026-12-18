"""Serve text artifacts from explicitly deployed legacy dashboard directories."""

from datetime import datetime, timezone
from html import escape
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from urllib.parse import parse_qsl, urlencode

# Classic scripts run with lib/ on sys.path. Other Classic pages import this
# adapter as part of lib. The native dashboard imports the reader directly.
if __package__:
    from .cti_artifacts import MAX_BYTES, artifact_fd, option_lines, read_artifact, read_artifact_bytes
else:
    from cti_artifacts import MAX_BYTES, option_lines, read_artifact

EVENT = re.compile(r"(?:Adding|Launching|Completed|New group)( [0-9]+:)")
VIEWS = {
    "file": ("show files", "file"),
    "build": ("Build log", "file"),
    "options": ("Display option file", "file"),
}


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
