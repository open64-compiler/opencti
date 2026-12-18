"""Classic failure report links and forms, including pre-cutover submissions."""
from email import policy
from email.parser import BytesParser
from html import escape
from itertools import groupby
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

from cti.classic_navigation import link_key
from lib.classic_navigation import destination
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links
from lib.classic_data import DAYS, classic_environment, perl_truth
from lib.classic_exports import update_cache
from lib.classic_known_failures import Campaign, StaleForm, form_revision

SCOPE = ("sched", "file", "opt", "view", "cache_dir", "day", "log", "prev_day", "prev_log",
         "filterin", "filterout", "sortresby", "limit", "link_back", "old_log")


def form(method):
    if method == "GET":
        query = os.environ.get("QUERY_STRING", "")
    elif method == "POST":
        length = int(os.environ["CONTENT_LENGTH"])
        if not 0 < length <= 8 * 1024 * 1024:
            raise ValueError("Invalid form length.")
        raw = sys.stdin.buffer.read(length)
        if len(raw) != length:
            raise ValueError("Incomplete form.")
        content = os.environ["CONTENT_TYPE"]
        kind = content.partition(";")[0].strip().lower()
        if kind == "multipart/form-data":
            # The retired CGI.pm forms used multipart, including repeated selects.
            header = ("Content-Type: " + content + "\r\n\r\n").encode("ascii")
            message = BytesParser(policy=policy.default).parsebytes(header + raw)
            if not message.is_multipart() or message.defects:
                raise ValueError("Incomplete multipart form.")
            fields = {}
            for part in message.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if not name or part.is_multipart() or part.get_filename() is not None:
                    raise ValueError("Expected text fields.")
                data = part.get_payload(decode=True)
                # Pre-cutover CGI.pm forms declared ISO-8859-1. Some browsers
                # submitted UTF-8 even without a per-part charset.
                try:
                    value = data.decode("utf-8")
                except UnicodeDecodeError:
                    value = data.decode("latin-1")
                fields.setdefault(name, []).append(value)
            return fields
        if kind != "application/x-www-form-urlencoded":
            raise ValueError("Expected a Classic form.")
        query = raw.decode("ascii")
    else:
        raise ValueError("Expected GET or POST.")
    return parse_qs(query, keep_blank_values=True, errors="strict", max_num_fields=25000)


def report_url(scope):
    # Keep the report's filters, but never redirect to a submitted host.
    back = scope.get("link_back") or os.environ.get("HTTP_REFERER", "")
    url = urlsplit(back.replace("@@@", "&"))
    if url.path.split("/")[-1] == "show-failures.cgi":
        args = parse_qs(url.query, keep_blank_values=True, max_num_fields=100)
        if args.get("sched") == [scope["sched"]]:
            return "./show-failures.cgi?" + urlencode(args, doseq=True)
    return "./show-failures.cgi?" + urlencode({"sched": scope["sched"], "known_failures": 1})


def bulk_form(ctx):
    def options(entries):
        for entry in entries.values():
            value = entry["log"] + "," + entry["test"]
            label = entry["log"] + " → " + entry["test"]
            yield f'<option value="{escape(value)}">{escape(label)}</option>'

    return f"""
<table><tr><th>Known failures</th><th>Failures on reference day ({ctx.day})</th></tr>
<tr><td><select multiple size="30" name="known_failures">{''.join(options(ctx.known))}</select></td>
<td><select multiple size="30" name="day_failures">{''.join(options(ctx.daily))}</select></td></tr>
<tr><td><input type="submit" name="delete" value="Delete"></td>
<td><label>Comments <input name="comments" size="50"></label>
<input type="submit" name="add" value="Add"></td></tr></table>"""


def case_link(entry):
    url = destination("case", entry["log"], entry["test"]) or (
        "./chk_test_errors.cgi?" + urlencode({"log": entry["log"], "arg": entry["test"]}))
    return (f'<a href="{escape(url)}" title="{escape(entry["message"])}">{escape(entry["test"])}</a> '
            f'<abbr title="{escape(entry["type"])}">{escape(entry["code"] or "")}</abbr>')


def bucket_form(ctx, scope):
    option = scope["opt"]
    url = destination("options", option) or (
        "./get-options-file.cgi?" + urlencode({"file": option, "view": scope.get("view", "")}))
    yield f'<p><a href="{escape(url)}">{escape(Path(option).name)}</a> {escape(scope.get("view", ""))}</p>'
    yield """<h2>Known failures</h2>
<p>Deletion here covers all days for a checked test in this bucket, including filtered records.
Use the schedule-wide editor to remove just one log's annotation.</p><table>"""
    # The Classic delete action is keyed by test, even if bulk edits added
    # separate notes for several days. Give it one unambiguous control.
    items = sorted(ctx.known.values(), key=lambda item: item["test"])
    for name, group in groupby(items, key=lambda item: item["test"]):
        yield (f'<tr><td><label><input type="checkbox" name="ck_delete_{escape(name)}">'
               f'Delete {escape(name)} for all days</label></td><td>')
        for item in group:
            yield (f'<div>{case_link(item)} · {escape(item["log"])}<br>'
                   f'{escape(item["comment"])} {escape(item["date"])}</div>')
        yield "</td></tr>"
    yield """</table>
<label><input type="radio" name="delete_opt" value="rd_delete" checked>Selected</label>
<label><input type="radio" name="delete_opt" value="rd_delete_alike_msg">Same diagnostic</label>
<label><input type="radio" name="delete_opt" value="rd_delete_alike_com">Same comment</label>
<input type="submit" name="delete" value="Delete">"""
    if not ctx.day:
        return
    cells = ctx.snapshot["buckets"][ctx.index]["cells"]
    previous = cells[scope.get("prev_day") or ctx.day]
    status = str((previous["status"] or [None])[0])
    prior = {item["test"]: item["type"] for item in previous["failures"]}
    known = {item["test"] for item in cells[ctx.day]["failures"] if item["known"]}
    alphabetical = scope.get("sortresby") == "ALPHABETIC"
    limit = max(1, int(scope.get("limit") or 300))
    entries = sorted(ctx.daily.values(), key=lambda item: item["test"])[:limit]
    if not alphabetical:
        entries.sort(key=lambda item: item["test"] in known)
    yield f'<h2>Failures on reference day ({ctx.day})</h2><table>'
    for item in entries:
        name, tags = item["test"], ""
        if not alphabetical:
            if name not in known:
                tags += '<strong title="Unknown">&lt;</strong> '
            if status == "0" or (status == "1" and prior.get(name) != item["type"]):
                tags += '<strong title="Regression">&reg;</strong> '
        yield (f'<tr><td>{tags}{case_link(item)}</td>'
               f'<td><label>Comment <input name="comm_{escape(name)}" size="45"></label></td></tr>')
    yield "</table>"
    if len(ctx.daily) > limit:
        url = "?" + urlencode({**scope, "limit": len(ctx.daily)})
        yield f'<a href="{escape(url)}">See all {len(ctx.daily)} failures</a>'
    yield """<p><label><input type="radio" name="add_opt" value="rd_add" checked>Commented tests</label>
<label><input type="radio" name="add_opt" value="rd_add_alike">Same diagnostic</label>
<label><input type="radio" name="add_opt" value="rd_add_pattern">Python pattern</label>
<input name="pattern_name" size="55"> <input type="submit" name="add" value="Add"></p>
<p>To match a pattern, comment one example. Use <code>no core dump</code> for missing diagnostics.
Matches can extend to other buckets on the reference day.</p>"""


def editor(ctx, scope):
    fields = {**scope, "revision": form_revision(ctx)}
    hidden = "".join(f'<input type="hidden" name="{key}" value="{escape(value)}">' for key, value in fields.items())
    controls = bulk_form(ctx) if ctx.index is None else "\n".join(bucket_form(ctx, scope))
    return f"""Content-Type: text/html; charset=utf-8\r
\r
<!doctype html><html><head><title>Update known failures</title>
<link rel="stylesheet" href="../css/homepages-v5.css"></head><body>
<a href="{escape(scope['link_back'])}">back to show failures</a> ·
<a href="../doc/update_known_failures.html">User Guide</a>
<h1>Update known failures</h1>
<form method="post" name="update_known_failures">{hidden}{controls}</form></body></html>"""


def native_review(page, scope, links):
    """Resolve a migrated bookmark. Never replay a submitted change."""
    schedule = scope["sched"]
    day = scope.get("day")
    filters = {key: scope[key] for key in ("filterin", "filterout") if scope.get(key)}
    if page == "update_cache":
        url = links.get(link_key("refresh", schedule, day))
        filters = {"old_log": int(perl_truth(scope.get("old_log")))}
    elif page == "update_all_known_failures":
        url = links.get(link_key("bulk", schedule))
        if day:
            filters["day"] = day
    else:
        key = [scope["opt"], scope.get("view", "")]
        if day:
            key.extend([day, scope["log"]])
        url = links.get(link_key("edit", schedule, "\0".join(key)))
    if not url:
        raise StaleForm("The selected scope has changed. Reopen the failure report.")
    if filters:
        url += "&" + urlencode(filters)
    return f"Status: 303 See Other\r\nLocation: {url}\r\nCache-Control: no-store\r\n\r\n"


def dispatch(root, page):
    method = os.environ["REQUEST_METHOD"]
    fields = form(method)
    if any(len(values) != 1 for key, values in fields.items() if key not in ("known_failures", "day_failures")):
        raise ValueError("Duplicate form field.")
    scope = {key: fields[key][0] for key in SCOPE if key in fields}
    if any(scope.get(key) and scope[key] not in DAYS for key in ("day", "prev_day")):
        raise ValueError("Invalid weekday.")
    schedule = scope["sched"]
    # Decide ownership and destination from a single fresh read. A broken
    # index must never authorize a write or a GET-triggered cache update.
    filename = os.getenv("OPENCTI_NAVIGATION_FILE")
    links = navigation_links(filename) if filename else {}
    if links and link_key("cutover", schedule) not in links:
        schedule = os.path.realpath(schedule)
    if link_key("cutover", schedule) in links:
        if method != "GET":
            raise StaleForm("This report has moved. Review the change again in the dashboard.")
        return native_review(page, {**scope, "sched": schedule}, links)
    campaign = Campaign(Path(scope["sched"]), classic_environment(root))
    scope["link_back"] = report_url(scope)
    if page == "update_cache":
        day = scope["day"]
        if method != "GET" or not day or Path(scope["file"]) != campaign.cache.with_name(f"errors.{day}.cache"):
            raise ValueError("Expected the schedule's daily cache.")
        update_cache(campaign.path, root, day=day, force=perl_truth(scope.get("old_log")))
        location = scope["link_back"]
    else:
        bulk = page == "update_all_known_failures"
        if method == "GET":
            return editor(campaign.context(scope, bulk=bulk), scope)
        # Only the old CGI.pm multipart forms predate revision fields.
        kind = os.environ["CONTENT_TYPE"].partition(";")[0].strip().lower()
        legacy = "revision" not in fields and kind == "multipart/form-data"
        campaign.edit(scope, fields, bulk=bulk, legacy=legacy)
        location = f"./{page}.cgi?" + urlencode(scope)
    return f"Status: 302 Found\r\nLocation: {location}\r\n\r\n"


def main(root, page):
    try:
        response = dispatch(root, page)
    except NavigationUnavailable as exc:
        response = f"Status: 503 Service Unavailable\r\nCache-Control: no-store\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{exc}\n"
    except StaleForm as exc:
        response = f"Status: 409 Conflict\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{exc}\n"
    except (KeyError, OSError, ValueError) as exc:
        response = "Status: 400 Bad Request\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
        response += f"Classic failure request failed. {exc}\n"
    sys.stdout.buffer.write(response.encode("utf-8"))
