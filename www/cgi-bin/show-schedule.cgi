#!/usr/bin/env python3
"""Classic schedule matrix CGI implemented in Python."""
from __future__ import annotations

from html import escape
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, quote, urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.classic_schedules import DAYS, snapshot, format_time
from lib.classic_data import classic_environment, perl_truth, read_schedule, schedule_payload
from lib.classic_navigation import destination
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links
from cti.classic_navigation import link_key

STATUS_COLORS = {"passed": "green", "failed": "blueviolet", "running": "orange",
                 "setup": "gray", "outdated": "gray", "unavailable": "red"}
OPTIONS = ("old_log", "actions", "show_setup", "show_version", "time_taken", "cellcolor")


def query_fields():
    raw = os.environ.get("QUERY_STRING", "")
    fields = parse_qs(raw, keep_blank_values=True, errors="strict", max_num_fields=100)
    for key, values in fields.items():
        if len(values) != 1 or len(values[0]) > 4096:
            raise ValueError(f"Duplicate or oversized field: {key}")
    return {key: values[0] for key, values in fields.items()}


def truth(value, default=False):
    if value is None:
        return default
    return value not in ("", "0", "false", "no")


def headers(status="400 Bad Request"):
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


def nav_destination(role, path, sched):
    if role == "schedule":
        path = sched
    return destination(role, path)


def normalize_fallback(url):
    if not url:
        return url
    return url.replace("./cgi-bin/", "./")


def render_customize(schedule_path):
    rows = "".join(
        f'<p><label><input type="checkbox" name="{name}" value="1"> {escape(label)}</label></p>'
        for name, label in (
            ("old_log", "Include older logs"),
            ("actions", "Actions column"),
            ("show_setup", "Show setup gaps"),
            ("show_version", "Compiler versions"),
            ("time_taken", "Run durations"),
            ("cellcolor", "Cell colors"),
        )
    )
    url = "./show-schedule.cgi?" + urlencode({"sched": schedule_path})
    return html_page("Show schedule", f"""<h1>Customize schedule page</h1>
<form method="get" action="./show-schedule.cgi"><input type="hidden" name="sched" value="{escape(schedule_path)}">
{rows}<input type="submit" value="Apply"></form>
<p><a href="{escape(url)}">Back to schedule</a></p>""")


def render_schedule(root, params):
    if params.get("customize"):
        return render_customize(params.get("sched", ""))
    sched = params.get("sched", "")
    if not sched:
        raise ValueError("No schedule file was specified.")
    path = Path(sched)
    if not path.is_absolute():
        raise ValueError("Specify an absolute schedule file.")
    env = classic_environment(root)
    schedule = read_schedule(path, env)
    payload = schedule_payload(schedule, path, env)
    defaults = payload.get("defaults", {})
    options = {
        "old_log": truth(params.get("old_log"), defaults.get("old_log", False)),
        "actions": truth(params.get("actions"), True),
        "show_setup": truth(params.get("show_setup"), defaults.get("show_setup", False)),
        "show_version": truth(params.get("show_version"), False),
        "time_taken": truth(params.get("time_taken"), False),
        "cellcolor": truth(params.get("cellcolor"), True),
    }

    def files(_name, role, artifact_path="", parent="", digest=""):
        url = nav_destination(role, artifact_path, sched)
        return url

    view = snapshot("schedule", payload, options, ".", files=files)
    # Native destinations and relative fallbacks.
    view["links"]["start"] = destination("start", sched) or normalize_fallback(view["links"].get("start"))
    view["links"]["schedule"] = destination("schedule", sched) or f"./get-file.cgi?{urlencode({'file': sched})}"
    report = destination("report", sched)
    if report:
        if options["old_log"]:
            report += "&old_log=1"
    else:
        report_params = {"sched": sched}
        if options["old_log"]:
            report_params["old_log"] = "1"
        report = "./show-failures.cgi?" + urlencode(report_params)
    view["links"]["failures"] = report
    for link_name in ("schedule", "failures", "start", "scheduler"):
        if view["links"].get(link_name):
            view["links"][link_name] = normalize_fallback(view["links"][link_name])
    for row in view["rows"]:
        row["option_href"] = normalize_fallback(row.get("option_href"))
        row["tmout"] = normalize_fallback(row.get("tmout"))
        for cell in row.get("cells") or []:
            if cell:
                cell["href"] = normalize_fallback(cell.get("href"))

    columns = view["columns"]
    head = ['<th nowrap bgcolor="#cccccc" align="center">Options file, view &nbsp;/&nbsp; dates</th>']
    for column in columns:
        label = escape(column["label"])
        if options["show_version"] and column.get("version"):
            label += "<br>" + escape(column["version"])
        head.append(f'<th nowrap bgcolor="#cccccc" align="center">{label}<br>fail / total</th>')
    head.append('<th nowrap bgcolor="#cccccc" align="center">TM out</th>')
    if options["actions"]:
        head.append('<th nowrap bgcolor="#cccccc" align="center">ACTIONS</th>')

    body_rows = []
    for row in view["rows"]:
        cell_html = [f'<td nowrap><a href="{escape(row.get("option_href") or "#")}">{escape(row["options"])}</a><br>{escape(row["tag"])}</td>']
        cells = row.get("cells") or []
        for index, column in enumerate(columns):
            cell = cells[index] if index < len(cells) else None
            if not cell:
                cell_html.append('<td nowrap align="center">&nbsp;</td>')
                continue
            status = cell.get("status") or "setup"
            color = STATUS_COLORS.get(status, "gray")
            if status == "setup":
                marker = "setup" if options.get("show_setup") else ""
                text = f'<b><font color="{color}">{marker}</font></b>'
                if cell.get("stamp"):
                    text += " - " + escape(cell["stamp"])
                cell_html.append(f'<td nowrap align="center"><a href="{escape(cell.get("href") or "#")}">{text}</a></td>')
                continue
            if status == "outdated" and not options["old_log"]:
                text = f'<b><font color="{color}">old_log</font></b>'
                if cell.get("stamp"):
                    text += " - " + escape(cell["stamp"])
                cell_html.append(f'<td nowrap align="center"><a href="{escape(cell.get("href") or "#")}">{text}</a></td>')
                continue
            label = escape(cell.get("day") or column["label"])
            text = f'<b><font color="{color}">{label}</font></b>'
            if cell.get("stamp"):
                text += " - " + escape(cell["stamp"])
            if cell.get("counts") is not None:
                failed, total = cell["counts"]
                text += f'<br>{failed} / {total}\n'
            if options["time_taken"] and cell.get("duration"):
                text += f'<br>[{escape(str(cell["duration"]))}]'
            cell_html.append(f'<td nowrap align="center"><a href="{escape(cell.get("href") or "#")}">{text}</a></td>')
        tmout = row.get("tmout")
        cell_html.append(f'<td nowrap><a href="{escape(tmout or "#")}">TM output</a></td>')
        if options["actions"]:
            cell_html.append(f'<td nowrap>{escape(str(row.get("actions") or ""))}</td>')
        body_rows.append("<tr>" + "".join(cell_html) + "</tr>")

    totals = view.get("totals") or []
    total_cells = ['<td nowrap><b>Total</b></td>']
    for index in range(len(columns)):
        item = totals[index] if index < len(totals) else {"failed": 0, "total": 0, "percent": "", "cumulative": "00:00:00", "elapsed": "00:00:00"}
        text = f'<b>{item["failed"]} / {item["total"]}</b>'
        if item.get("percent"):
            text += f' {item["percent"]}%'
        if options["time_taken"]:
            text += f'<br>{item.get("cumulative", "")}<br>{item.get("elapsed", "")}'
        total_cells.append(f'<td nowrap align="center">{text}</td>')
    total_cells.append('<td nowrap align="center">&nbsp;</td>')
    if options["actions"]:
        total_cells.append('<td nowrap>&nbsp;</td>')
    body_rows.append("<tr>" + "".join(total_cells) + "</tr>")

    menu = " ".join(f'<a href="{escape(item["href"])}">{escape(item["label"])}</a>'
                    for item in view.get("menu", []))
    links = view.get("links", {})
    old_toggle = {**params, "old_log": "0" if options["old_log"] else "1"}
    old_toggle.pop("customize", None)
    nav = [f'<a href="{escape(links.get("failures") or "#")}">Show failures</a>',
           f'<a href="{escape(links.get("schedule") or "#")}">Schedule file</a>',
           f'<a href="{escape(links.get("start") or "#")}">Start tests</a>',
           f'<a href="./show-schedule.cgi?{urlencode(old_toggle)}">'
           f'{"Hide older logs" if options["old_log"] else "Include older logs"}</a>',
           f'<a href="./show-schedule.cgi?{urlencode({**params, "customize": 1})}">Customize</a>']
    if links.get("scheduler"):
        nav.append(f'<a href="{escape(links["scheduler"])}">dTM status</a>')
    if menu:
        nav.append(menu)
    body = (f'<h1>{escape(view.get("title") or "Schedule")}</h1>'
            f'<p>{" | ".join(nav)}</p>'
            f'<p>Schedule: <a href="{escape(links.get("schedule") or "#")}">{escape(sched)}</a></p>'
            '<table class="schedule-table" border="1" cellspacing="1" cellpadding="2">'
            '<thead><tr>' + "".join(head) + '</tr></thead>'
            '<tbody>' + "".join(body_rows) + '</tbody></table>')
    return html_page("Show schedule", body)


def main():
    try:
        params = query_fields()
        method = os.environ.get("REQUEST_METHOD", "GET")
        if method not in ("GET", "HEAD"):
            raise ValueError("Expected a GET request.")
        if not params.get("customize"):
            links, routing_error = routing_index()
            if routing_error:
                sys.stdout.buffer.write(routing_error.encode("utf-8"))
                return
            target = cutover_target(links, params.get("sched", ""))
            if target:
                url = (links.get(link_key("matrix", target)) or
                       links.get(link_key("matrix", params.get("sched", ""))))
                if url:
                    url = append_native_params(url, params,
                                               ("actions", "time_taken", "old_log", "show_setup",
                                                "show_version", "cellcolor"))
                    output = ("Status: 303 See Other\r\nLocation: " + url +
                              "\r\nCache-Control: no-store\r\n\r\n")
                    sys.stdout.buffer.write(output.encode("utf-8"))
                    return
        body = render_schedule(ROOT, params)
        status = ""
    except PermissionError as exc:
        status, body = "403 Forbidden", html_page("Show schedule", f"<pre>Error: {escape(str(exc))}</pre>")
    except (KeyError, OSError, ValueError) as exc:
        status, body = "400 Bad Request", html_page("Show schedule", f"<pre>Error: {escape(str(exc))}</pre>")
    except Exception as exc:  # never expose a raw CGI traceback
        status, body = "500 Internal Server Error", html_page("Show schedule", f"<pre>Error: {escape(str(exc))}</pre>")
    sys.stdout.buffer.write((headers(status) + body).encode("utf-8"))


if __name__ == "__main__":
    main()
