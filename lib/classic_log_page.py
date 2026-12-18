"""Render the read-only Classic summary log and its case links."""

from datetime import datetime, timezone
from html import escape
from io import StringIO
from pathlib import Path
import re
import stat
from urllib.parse import urlencode

from cti.classic_details import PREVIEW_LINES, PREVIEW_LIMIT, child_parts, within
from cti.classic_refresh import diagnostic as lookup_diagnostic, directory_files
from lib.classic_navigation import destination, terminal
from lib.cti_artifact_cgi import MAX_BYTES, artifact_fd, read_artifact


def link(url, description, *, native=None, **params):
    if native:
        url = native
    elif params:
        url += "?" + urlencode(params)
    return f'<a href="{escape(url)}">{escape(str(description))}</a>'


def metadata(log):
    info = log.info
    return (f"<h2>{escape(str(log.path))}</h2><p>{stat.filemode(info.st_mode)} · {info.st_size} bytes · "
            f"{datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()}</p>")


def show_limit(params):
    value = params.get("show") or "300"
    if value == "all":
        return None
    if not re.fullmatch("[0-9]+", value):
        raise ValueError("Expected a count or all.")
    return int(value) or 300


def preview_count(depth):
    if not depth or depth == "all":
        return 0
    if not re.fullmatch("[0-9]+", depth) or int(depth) > PREVIEW_LINES:
        raise ValueError("Invalid preview line count.")
    return int(depth)


def work_directory(log):
    value = log.header.get("TEST_WORK_DIR", "")
    path = Path(value)
    if path.is_absolute() and ".." not in path.parts and "\0" not in value and within(path, log.roots):
        return path
    return None


def header_line(log, line):
    setting = re.match(r"^(?:# )?(TEST_WORK_DIR|OPTIONS_FILE)\s*-->\s*(.+)$", line)
    if setting:
        name, value = setting.groups()
        prefix = escape(line[:setting.start(2)])
        if name == "OPTIONS_FILE":
            return prefix + link("get-options-file.cgi", value, native=destination("options", value),
                                 file=value, view=log.header.get("VIEW", ""))
        work = work_directory(log)
        if work and Path(value) == work:
            return prefix + link(work.as_uri(), value)
    elif url := re.match(r"^(?:# )?(https?://\S+)", line):
        return escape(line[:url.start(1)]) + link(url[1], url[1]) + escape(line[url.end(1):])
    return escape(line)


def diagnostic(log, test):
    """Look up a summary case only, with the web reader's size and link checks."""
    work = work_directory(log)
    if work and test in log.cases:
        return lookup_diagnostic(work, test, log.cases[test], log.roots)
    return ""


def change_note(log, test):
    # The regression driver and comparison script both write NAME[.ext].file.
    # Like the Classic viewer, match the part before the first dot.
    parts = child_parts(test)
    stem = parts[-1].partition(".")[0]
    directory = work_directory(log).joinpath(*parts[:-1])
    for path in reversed(directory_files(directory, log.roots)):
        if not path.name.endswith(".file") or path.name.partition(".")[0] != stem:
            continue
        try:
            text, _ = read_artifact(path, log.roots)
        except (OSError, OverflowError):
            continue
        marker = re.fullmatch(r"([0-9]{1,6}):([^:\r\n]{1,4096})(?::[^\r\n]*)?", text.strip())
        if marker:
            when = "today" if marker[1] == "0" else f"{marker[1]} days ago"
            return f" --&gt; File {escape(marker[2])} was updated {when}"
    return ""


def case_link(log, test, inspect, *, report_changes=False):
    target = terminal(log.path, test)
    anchor = link("chk_test_errors.cgi", "[details]" if target else test, native=destination("case", log.path, test),
                  details=PREVIEW_LINES, log=log.path, arg=test)
    if target:
        anchor = link(target, test) + " " + anchor
    message = diagnostic(log, test) if inspect else ""
    if not message:
        return anchor
    note = change_note(log, test) if report_changes else ""
    return f'<b><acronym title="{escape(message[:PREVIEW_LIMIT])}">{anchor}</acronym></b>{note}'


def navigation(log, params, expanded):
    toggle = dict(params)
    if expanded:
        toggle.pop("details")
    else:
        toggle["details"] = 20
    links = [link("get-log-file.cgi", "Concise" if expanded else "Details", **toggle)]
    if expanded and params["details"] != "all":
        links.append(link("get-log-file.cgi", "details=all", details="all", **toggle))
    links.extend([link("rerun_test.cgi", "Rerun", native=destination("rerun", log.path), log=log.path),
                  link("remaster-test.cgi", "Remaster", native=destination("remaster", log.path), log=log.path)])
    output = Path(str(log.path) + ".tmout")
    try:
        with artifact_fd(output, log.roots) as (_, info):
            available = info.st_size <= MAX_BYTES
    except OSError:
        available = False
    if available:
        links.append(link("get-file.cgi", "TM output", native=destination("tmout", output), file=output))
    return "<p><b>" + "&nbsp;&nbsp;&nbsp;".join(links) + "</b></p>"


def render(log, params):
    limit = show_limit(params)
    depth = params.get("details")
    lookup = params.get("lookup") or "1"
    if lookup not in {"0", "1"}:
        raise ValueError("Invalid lookup option.")
    count = preview_count(depth)
    expanded = depth == "all" or count > 0
    if expanded:
        from lib.classic_case_page import inline_details

    query = {key: params[key] for key in ("show", "details", "lookup") if key in params}
    query["log"] = log.path
    more = link("get-log-file.cgi", "show=all", **{**query, "show": "all"})
    body = StringIO()
    body.write(metadata(log) + navigation(log, query, expanded) + "<pre><code>")
    # Bound repeated expansions separately so the remaining case links stay usable.
    previews = MAX_BYTES
    remaining = 4 * MAX_BYTES
    number = 0
    for line in log.text.splitlines():
        if line.startswith("# Total Number of "):
            number = 1  # Classic counts the heading as the first row of each group.
        test = line.strip()
        if not test or test not in log.cases:
            row = header_line(log, line) + "\n"
        else:
            number += 1
            inspect = limit is None or number < limit
            row = ""
            if number == limit:
                row += (f"</code></pre><p>No more attempts to look up the error messages. "
                        f"Use {more} to get all the error messages.</p><pre><code>")
            anchor = case_link(log, test, inspect and lookup == "1", report_changes=True)
            row += line.replace(test, anchor, 1) + "\n"
            if inspect and expanded and previews >= 0:
                details = inline_details(log, test, count)
                previews -= len(details.encode())
                if previews < 0:
                    row += "[Inline preview limit reached. Open individual case links for more.]\n"
                elif details:
                    row += f'</code></pre><div style="margin-left: 40px">{details}</div><pre><code>'
        remaining -= len(row.encode())
        if remaining < 0:
            body.write("[Display limit reached. " + link("get-file.cgi", "Open the log",
                                                          native=destination("log", log.path), file=log.path) + "]")
            break
        body.write(row)
    body.write("</code></pre>")
    return body.getvalue()
