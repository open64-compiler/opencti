#!/usr/bin/env python3
"""Classic failure report CGI implemented in Python."""
from __future__ import annotations

from dataclasses import replace
from html import escape
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, quote, urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.classic_failures import BOOLEANS, FIELDS, LISTS, load_links, read_filters
from lib.classic_data import (DAYS, classic_environment, perl_truth, read_schedule,
                              schedule_payload)
from lib.classic_exports import cache_directory, failure_snapshot
from lib.classic_failure_cgi import form as cgi_form
from lib.classic_known_failures import import_known
from lib.classic_navigation import destination
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links
from cti.classic_navigation import link_key


def parse_query(raw):
    raw = raw.replace(";", "&")
    fields = parse_qs(raw, keep_blank_values=True, errors="strict", max_num_fields=200)
    return {key: values[-1] for key, values in fields.items()}


def query_fields():
    method = os.environ.get("REQUEST_METHOD", "GET")
    body = cgi_form(method)
    fields = {key: values[-1] for key, values in body.items()}
    query = parse_query(os.environ.get("QUERY_STRING", ""))
    # For POST, report scope options such as cache_dir may remain in the URL.
    for key, value in query.items():
        fields.setdefault(key, value)
    return method, fields


def truth(value, default=False):
    if value is None:
        return default
    return str(value) not in ("", "0", "false", "no")


def headers(status=""):
    prefix = f"Status: {status}\r\n" if status else ""
    return (prefix + "Content-Type: text/html; charset=utf-8\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n\r\n")


def html_page(title, body):
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{escape(title)}</title>"
            "<link rel=\"stylesheet\" href=\"../css/homepages-v5.css\"></head>"
            f"<body>{body}</body></html>")


def routing_index():
    filename = os.environ.get("OPENCTI_NAVIGATION_FILE", "")
    if not filename:
        return None, None
    try:
        return navigation_links(filename), None
    except NavigationUnavailable:
        return None, ("Status: 503 Service Unavailable\r\nCache-Control: no-store\r\n"
                      "Content-Type: text/plain; charset=utf-8\r\n\r\n"
                      "Report routing is unavailable. No Classic changes were made.\n")


def cutover_target(links, sched):
    if not links or not sched:
        return ""
    if links.get(link_key("cutover", sched)):
        return sched
    try:
        real = os.path.realpath(sched)
    except OSError:
        real = sched
    if real != sched and links.get(link_key("cutover", real)):
        return real
    return ""


def append_native_params(url, params, keys):
    for key in keys:
        if key not in params:
            continue
        value = params[key]
        if key not in ("filterin", "filterout", "bucketin", "bucketout", "bucketsort", "sortresby", "limit"):
            value = "1" if truth(value) else "0"
        url += "&" + key + "=" + quote(str(value), safe="")
    return url


def redirect_response(url):
    return ("Status: 303 See Other\r\nLocation: " + url +
            "\r\nCache-Control: no-store\r\n\r\n")


def normalize(url):
    if not url:
        return url
    return url.replace("./cgi-bin/", "./")


def error_page(title, message, status="400 Bad Request"):
    return headers(status) + html_page(title, f"<pre>Error: {escape(str(message))}</pre>")


def render_customize(sched):
    url = "./show-failures.cgi?" + urlencode({"sched": sched})
    return html_page("Show Failures", f"""<h1>Customize failure report</h1>
<form method="get" action="./show-failures.cgi"><input type="hidden" name="sched" value="{escape(sched)}">
<label>Maximum messages per cell <input name="limit" value="12" size="5"></label><br>
<label><input type="checkbox" name="old_log" value="1"> Include older logs</label><br>
<label><input type="checkbox" name="known_failures" value="1"> Include known failures</label><br>
<input type="submit" value="Apply"></form><p><a href="{escape(url)}">Back to report</a></p>""")


def import_form(sched):
    action = "./show-failures.cgi?" + urlencode({"sched": sched})
    return f"""<h2>Import known failures</h2>
<form method="post" action="{escape(action)}">
<p>From schedule <input type="text" name="from_schedule" size="80" value=""></p>
<input type="hidden" name="to_schedule" value="{escape(sched)}">
<input type="submit" value="Import known failures"></form>"""


def render_failures(root, params):
    if params.get("customize"):
        return render_customize(params.get("sched", ""))
    sched = params.get("sched", "")
    if not sched:
        raise ValueError("No schedule file was specified.")
    path = Path(sched)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Specify an absolute schedule file.")
    env = classic_environment(root)
    schedule = read_schedule(path, env)

    configured_cache = cache_directory(schedule, path, env)
    override = params.get("cache_dir")
    read_only = False
    cache_dir = configured_cache
    if override is not None:
        requested = Path(override).resolve() if override else None
        configured = configured_cache.resolve()
        if override and requested != configured:
            read_only = True
            cache_dir = requested
            schedule = replace(schedule, variables={
                **schedule.variables, "$SCHED_Cache_dir": str(cache_dir)})
        else:
            # Normalized schedule cache keeps all controls and a clean import URL.
            params.pop("cache_dir", None)
    payload = schedule_payload(schedule, path, env)
    defaults = payload.get("defaults", {})

    # Normalize accepted CGI boolean spellings (1/0/OK) before shared validation.
    normalized = {}
    for key in FIELDS:
        if key in params:
            value = params[key]
            if key in BOOLEANS:
                normalized[key] = "1" if truth(value) else "0"
            else:
                normalized[key] = value
    base_defaults = {
        "old_log": defaults.get("old_log", False),
        "show_setup": defaults.get("show_setup", False),
        "known_failures": perl_truth(schedule.variables.get("$SCHED_known_failures")),
        "show_rerun": True,
    }
    filters = read_filters(urlencode(normalized), base_defaults)

    data = failure_snapshot(schedule, path, env, editable=False, read_logs=True)
    now = int(time.time())

    # Native destinations from the exported navigation index.
    def files(_name, role, item_path="", parent="", digest=""):
        if role == "daily-cache":
            actual = cache_dir / f"errors.{item_path}.cache"
            return destination("daily-cache", str(actual)) or destination("daily-cache", item_path)
        if role == "known-cache":
            actual = cache_dir / "errors.known_failures.cache"
            return destination("known-cache", str(actual))
        if role == "rerun":
            return destination("log", item_path, parent and "" or "")
        if role == "log":
            return destination("log", item_path)
        if role == "options":
            return destination("options", item_path)
        if role == "tmout":
            return destination("tmout", item_path)
        return destination(role, item_path)

    def details(_name, log_path, _digest, test):
        return destination("case", str(log_path), test)

    bindings = {}
    session_file = os.environ.get("CTI_SESSION_LINKS_FILE")
    origin = os.environ.get("OPENCTI_LINK_ORIGIN", "")
    if session_file and origin:
        try:
            bindings = load_links(Path(session_file), origin)
        except (OSError, ValueError, TypeError):
            bindings = {}

    view = cti_page_data("show-failures", payload, data, filters, ".", bindings, now,
                         editable=False, details=details, files=files, refreshable=read_only)

    # Rewrite report links through the navigation index where available and use
    # CGI-relative fallbacks otherwise.
    links = view.get("links", {})
    schedule_link = destination("schedule", sched) or f"./get-file.cgi?{urlencode({'file': sched})}"
    links["schedule"] = schedule_link
    for key, value in list(links.items()):
        links[key] = normalize(value)
        if value and key in ("known_import", "known_edit") and not read_only:
            # Native destinations for editors are supplied by the navigation index.
            role = "import" if key == "known_import" else "bulk"
            native = destination(role, sched)
            if native:
                links[key] = native
    for column in view.get("columns", []):
        column["cache"] = normalize(column.get("cache"))
        column["refresh"] = normalize(column.get("refresh"))
    for row in view.get("rows", []):
        row["option_href"] = normalize(row.get("option_href"))
        row["known_update"] = normalize(row.get("known_update"))
        for cell in row.get("cells") or []:
            if not cell:
                continue
            cell["log"] = normalize(cell.get("log"))
            cell["update"] = normalize(cell.get("update"))
            for failure in cell.get("failures", []):
                failure["detail"] = normalize(failure.get("detail"))
            for rerun in cell.get("reruns", []):
                rerun["href"] = normalize(rerun.get("href"))

    show_known = filters["known_failures"] or filters["only_known_failures"]
    columns = view.get("columns", [])
    head = ['<th nowrap bgcolor="#cccccc" align="center">Options file, view, keywords &nbsp;/&nbsp; log files</th>']
    if show_known:
        known_cache = normalize(links.get("known_cache"))
        known_label = f'<a href="{escape(known_cache or "#")}"><b>known_failures</b></a>' if known_cache else "<b>known_failures</b>"
        head.append(f'<th nowrap bgcolor="#cccccc" align="center">{known_label}</th>')
    for column in columns:
        cache_link = column.get("cache")
        label = f'<a href="{escape(cache_link or "#")}"><b>{escape(str(column.get("label") or column.get("day") or ""))}</b></a>'
        label += "<br>[ unknown failures / known failures / passes / total ]"
        if filters.get("show_version") and column.get("version"):
            label += "<br>" + escape(str(column["version"]))
        head.append(f'<th nowrap bgcolor="#cccccc" align="center">{label}</th>')
    head.append('<th nowrap bgcolor="#cccccc" align="center">OPTIONS</th>')

    rows_html = []
    for row in view.get("rows", []):
        bucket = data["buckets"][row["id"]] if row.get("id") is not None and row["id"] < len(data.get("buckets", [])) else None
        cells_html = []
        option_url = row.get("option_href")
        option = (f'<a href="{escape(option_url or "#")}">{escape(str(row.get("options") or ""))}</a>'
                  if option_url else escape(str(row.get("options") or "")))
        keywords = " ".join(row.get("keywords") or [])
        cells_html.append(f'<td nowrap>{option}<br>{escape(str(row.get("tag") or ""))}<br><i>{escape(keywords)}</i></td>')
        if show_known:
            known_items = []
            for item in row.get("known", []) or []:
                detail = destination("case", item.get("log", ""), item.get("test", "")) if item.get("log") else None
                name = escape(str(item.get("test") or ""))
                test_link = (f'<a href="{escape(detail)}">{name}</a>' if detail else name)
                comment = escape(str(item.get("comment") or ""))
                code = escape(str(item.get("code") or ""))
                date = escape(str(item.get("date") or ""))
                known_items.append(f'<div>{test_link} <abbr title="{escape(str(item.get("type") or ""))}">{code}</abbr> '
                                   f'{comment} <small>{date}</small></div>')
            update = row.get("known_update")
            if update and not read_only:
                known_items.append(f'<div><a href="{escape(update)}">update known failures</a></div>')
            cells_html.append('<td nowrap>' + ("".join(known_items) or "&nbsp;") + '</td>')
        cells = row.get("cells") or []
        for index, column in enumerate(columns):
            cell = cells[index] if index < len(cells) else None
            if not cell:
                cells_html.append('<td nowrap>&nbsp;</td>')
                continue
            cell_log = ""
            if bucket is not None:
                raw_cell = (bucket.get("cells") or {}).get(column.get("day"))
                if raw_cell:
                    cell_log = raw_cell.get("log", "")
            parts = []
            status = str(cell.get("status") or "")
            status_label = {"passed": "Passed", "failed": "Failed", "running": "Running",
                            "setup": "setup", "outdated": "old_log", "unavailable": "unavailable"}.get(status, status)
            if cell.get("log"):
                parts.append(f'<a href="{escape(cell["log"])}"><b>{escape(status_label)}</b></a>')
            else:
                parts.append(f'<b>{escape(status_label)}</b>')
            for failure in cell.get("failures", []) or []:
                markers = ""
                if failure.get("marked_unknown"):
                    markers += "<font color='red'><b>&lt;</b></font> "
                if failure.get("regression"):
                    markers += "<font color='red'><b title=\"Regression\">&reg;</b></font> "
                name = escape(str(failure.get("test") or ""))
                detail = (destination("case", str(cell_log), failure.get("test", "")) if cell_log else None)
                if not detail:
                    detail = failure.get("detail")
                if not detail and cell_log:
                    detail = "./chk_test_errors.cgi?" + urlencode({"details": 1000, "log": cell_log,
                                                                   "arg": failure.get("test", "")})
                detail = normalize(detail)
                if detail:
                    test_html = f'<a href="{escape(detail)}" title="{escape(str(failure.get("message") or ""))}">{name}</a>'
                else:
                    test_html = f'<acronym title="{escape(str(failure.get("message") or ""))}">{name}</acronym>'
                code = escape(str(failure.get("code") or ""))
                terminal = failure.get("terminal")
                terminal_html = f' <a href="{escape(terminal)}">Terminal</a>' if terminal else ""
                parts.append(f'<div>{markers}{test_html} <acronym title="{escape(str(failure.get("type") or ""))}">{code}</acronym>'
                             f'{terminal_html}</div>')
            parts.append(f'<div>[ {cell.get("unknown_count", 0)} / {cell.get("known_count", 0)} / '
                         f'{cell.get("passed", 0)} / {cell.get("total", 0)} ]'
                         f'{(" - " + escape(str(cell["stamp"]))) if cell.get("stamp") else ""}</div>')
            if cell.get("update") and not read_only:
                parts.append(f'<div><a href="{escape(cell["update"])}">update known failures</a></div>')
            for rerun in cell.get("reruns", []) or []:
                parts.append(f'<div><a href="{escape(rerun.get("href") or "#")}">{escape(str(rerun.get("label") or "rerun"))}</a></div>')
            cells_html.append('<td nowrap>' + "".join(parts) + '</td>')
        cell_links = []
        if show_known:
            cell_links.append(f'<a href="{escape(normalize(links.get("known_edit")) or "#")}">update all known failures</a>'
                              if not read_only else "")
        uniq = []
        for item in cell_links:
            if item and item not in uniq:
                uniq.append(item)
        cells_html.append(f'<td nowrap>{"<br>".join(uniq) if uniq else "&nbsp;"}</td>')
        rows_html.append("<tr>" + "".join(cells_html) + "</tr>")

    body = []
    title = view.get("title") or "Show Failures"
    body.append(f'<h1>{escape(title)}</h1>')
    nav_links = [f'<a href="{escape(schedule_link)}">Schedule file</a>']
    report_target = destination("report", sched)
    if report_target:
        nav_links.append(f'<a href="{escape(report_target)}">Show failures</a>')
    matrix_target = destination("matrix", sched)
    if matrix_target:
        if filters["old_log"]:
            matrix_target += "&old_log=1"
        nav_links.append(f'<a href="{escape(matrix_target)}">Show schedule</a>')
    else:
        nav_links.append(f'<a href="./show-schedule.cgi?{urlencode({"sched": sched, **({"old_log": "OK"} if filters["old_log"] else {})})}">Show schedule</a>')
    registry_options = destination("registry", "options")
    registry_results = destination("registry", "results")
    if registry_options:
        nav_links.append(f'<a href="{escape(registry_options)}">Options reference</a>')
    if registry_results:
        nav_links.append(f'<a href="{escape(registry_results)}">Results reference</a>')
    body.append('<p>' + " | ".join(nav_links) + '</p>')
    body.append(f'<p>Schedule: <a href="{escape(schedule_link)}">{escape(sched)}</a></p>')
    if read_only:
        body.append('<p><strong>Read-only report.</strong> This cache directory differs from the schedule\'s cache. '
                    'Remove the cache_dir override to refresh, edit or import known failures.</p>')
    if params.get("import_known_failures") and not read_only:
        body.append(import_form(sched))
    else:
        imp = normalize(links.get("known_import"))
        if imp and not read_only:
            body.append(f'<p><a href="{escape(imp)}">Import known failures</a></p>')
    body.append('<table class="failure-table" border="1" cellspacing="1" cellpadding="2"><thead><tr>'
                + "".join(head) + '</tr></thead><tbody>' + "".join(rows_html) + '</tbody></table>')
    if not read_only:
        footer = ['<td>Refresh C/S error log</td>']
        if show_known:
            known_edit = normalize(links.get("known_edit"))
            footer.append(f'<td><a href="{escape(known_edit or "#")}">Refresh known failures</a></td>')
        for column in columns:
            refresh = column.get("refresh")
            footer.append(f'<td><a href="{escape(refresh or "#")}">Refresh C/S error log</a></td>')
        footer.append('<td>&nbsp;</td>')
        body.append('<table border="1" cellspacing="1" cellpadding="2"><tr>' + "".join(footer) + '</tr></table>')
    return html_page("Show Failures", "".join(body))


# Imported late to keep module imports easy to inspect.
from cti.classic_failures import page_data as cti_page_data


def do_post(root, params):
    target_value = params.get("to_schedule") or params.get("sched") or ""
    links, routing_error = routing_index()
    if routing_error:
        return routing_error
    if cutover_target(links, target_value):
        return ("Status: 409 Conflict\r\nContent-Type: text/plain; charset=utf-8\r\n"
                "Cache-Control: no-store\r\n\r\n"
                "This report has moved. Reopen Import known failures in the dashboard.\n")
    if "cache_dir" in params:
        return ("Status: 400 Bad Request\r\nContent-Type: text/plain; charset=utf-8\r\n"
                "Cache-Control: no-store\r\n\r\n"
                "Cache overrides are read-only. Reopen the report without cache_dir to import known failures.\n")
    sched = target_value
    if not sched:
        raise ValueError("No schedule file was specified.")
    path = Path(sched)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Specify an absolute schedule file.")
    env = classic_environment(root)
    schedule = read_schedule(path, env)
    source = params.get("from_schedule", "").strip()
    destination_path = params.get("to_schedule", "").strip()
    if not source:
        raise ValueError("Fill in a schedule file name from where to import the list of known failures !")
    if not source.startswith("/") or not Path(source).exists():
        raise ValueError("The specified schedule file doesn't exist !")
    if not destination_path:
        raise ValueError("Specify a destination schedule file.")
    count, skipped = import_known(root, Path(source), Path(destination_path))
    refresh_url = "./show-failures.cgi?" + urlencode({"sched": destination_path})
    body = html_page("Import known failures",
                     f'<meta http-equiv="Refresh" content="3;url={escape(refresh_url)}">'
                     f"<pre>Imported {count} annotations. Skipped {skipped} unmatched annotations.</pre>")
    return headers() + body


def main():
    method = "GET"
    try:
        method, params = query_fields()
        if method == "POST":
            output = do_post(ROOT, params)
        elif method in ("GET", "HEAD"):
            if params.get("customize"):
                output = headers() + render_failures(ROOT, params)
            else:
                links, routing_error = routing_index()
                if routing_error:
                    output = routing_error
                else:
                    target = cutover_target(links, params.get("sched", ""))
                    if target and not params.get("cache_dir"):
                        if params.get("import_known_failures"):
                            role = "import"
                        elif params.get("only_known_failures") and params.get("ascii"):
                            role = "ascii"
                        else:
                            role = "report"
                        native = links.get(link_key(role, target))
                        if native:
                            native = append_native_params(native, params,
                                ("filterin", "filterout", "bucketin", "bucketout", "bucketsort",
                                 "sortresby", "limit", "known_failures", "only_known_failures",
                                 "old_log", "show_setup", "show_version", "show_rerun", "cellcolor",
                                 "suppress_no_fails", "full_known_failures"))
                            output = redirect_response(native)
                        else:
                            output = headers() + render_failures(ROOT, params)
                    else:
                        output = headers() + render_failures(ROOT, params)
        else:
            output = error_page("Show Failures", "Expected GET or POST.")
    except Exception as exc:
        status = getattr(exc, "status", 400)
        labels = {400: "Bad Request", 403: "Forbidden", 404: "Not Found", 409: "Conflict"}
        message = getattr(exc, "message", None) or str(exc)
        if getattr(exc, "status", None) is None:
            status = 403 if isinstance(exc, PermissionError) else 400
        output = error_page("Show Failures", message,
                            f"{status} {labels.get(status, 'Bad Request')}")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
