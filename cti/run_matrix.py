"""Render the most recent retained run per group and local calendar date."""

from collections import defaultdict
from datetime import datetime
from html import escape
from urllib.parse import parse_qs, quote

from .api import APIError
from .presentation import run_presentation
from .test_launcher import ACTIVE, REQUEST

DATE_COLUMNS = 7


def started_at(run):
    timestamp = run.get("started_at")
    if not isinstance(timestamp, str) or not timestamp:
        return None
    try:
        recorded = datetime.fromisoformat(timestamp.removesuffix("Z") + ("+00:00" if timestamp.endswith("Z") else ""))
    except ValueError:
        try:
            return datetime.strptime(timestamp, "%a %b %d %H:%M:%S %Y")
        except ValueError:
            return None
    return recorded.astimezone().replace(tzinfo=None) if recorded.tzinfo else recorded


def matrix_rows(sources, by_time=False, unavailable=None, degraded=None):
    dates = set()
    undated = False
    rows = []
    for index, (source, load) in enumerate(sources):
        try:
            catalog = load()
        except APIError as exc:
            if unavailable is None:
                raise
            unavailable.append((source, str(exc)))
            continue
        if degraded is not None and catalog.unavailable_objects:
            degraded.append(source)
        campaigns = defaultdict(dict)
        attempts = defaultdict(list)
        for attempt_id in catalog.original_attempts:
            attempt = catalog.items["attempt"][attempt_id]
            attempts[attempt["run_id"]].append(attempt)
        for sequence, run in enumerate(catalog.items["run"].values()):
            when = started_at(run)
            day = (when if by_time else when.date()) if when else None
            if day is None:
                undated = True
            else:
                dates.add(day)
            groups = tuple(run.get("test_groups") or ())
            target = run.get("target_id"), run.get("target_machine")
            order = (when or datetime.min, run.get("order", 0), sequence)
            regressed = catalog.run_regressions.get(run["id"], ())
            cells = campaigns[run["campaign_id"], groups, target, None]
            if day not in cells or cells[day][0] < order:
                cells[day] = (order, run, len(regressed))
            if len(groups) > 1:
                for group in groups:
                    cells = campaigns[run["campaign_id"], groups, target, group]
                    if day in cells and cells[day][0] >= order:
                        continue
                    members = [attempt for attempt in attempts[run["id"]]
                               if attempt["test"] == group or attempt["test"].startswith(group + "/")]
                    if not members:
                        continue
                    known = [attempt["status"] for attempt in members]
                    totals = [len(known), known.count("passed"), known.count("failed")]
                    cells[day] = (order, {**run, "totals": totals, "test_group": group},
                                  sum(attempt["id"] in regressed for attempt in members))
        prefix = f"/sources/{index}" if index else ""
        for (key, groups, target, group), cells in campaigns.items():
            if cells:
                label = " + ".join(groups) if groups else catalog.items["campaign"][key]["label"]
                context = " · ".join(part for part in (source, target[1], label if group else None) if part)
                rows.append((group or label, context, prefix, cells))
    columns = sorted(dates, reverse=True)[:DATE_COLUMNS]
    if undated:
        columns.append(None)
    return columns, sorted(rows, key=lambda row: (row[0].casefold(), row[1].casefold()))


def run_cell(cell, prefix):
    if cell is None:
        return '<td class="muted"><span aria-label="No recorded run">—</span></td>'
    order, run, regressions = cell
    presentation = run_presentation(run)
    totals = presentation["totals"]
    result = escape(presentation["label"])
    style = "pending"
    url = f'{prefix}/?run={run["id"]}'
    if run.get("test_group"):
        url += "&amp;test_group=" + quote(run["test_group"], safe="")
    attributes = ""
    if presentation["complete"]:
        total, passed, failed = totals
        result = f'<span class="pass-count">{passed:,}</span> / {total:,}'
        style = "regressed" if regressions else "with-failures" if failed else "all-passed" if total else "pending"
        if failed:
            url += "&amp;include=failed#attempts"
            attributes = ' target="_blank" rel="noopener"'
    time = order[0].strftime("%H:%M:%S") if order[0] != datetime.min else ""
    detail = time or run.get("slot") or run["label"]
    if regressions:
        detail += f' · {regressions:,} regression' + ("s" if regressions != 1 else "")
    comparison = run.get("baseline_comparison")
    reference = f'<small><a href="{prefix}{comparison}">Baselines</a></small>' if comparison else ""
    return (f'<td class="{style}"><a href="{url}"{attributes} title="{escape(run["label"])}">{result}</a>'
            f'<small>{escape(detail)}</small>{reference}</td>')


def matrix_query(query):
    try:
        fields = parse_qs(query, keep_blank_values=True, max_num_fields=2, strict_parsing=True) if query else {}
        if fields.keys() - {"view", "submission"} or any(len(values) != 1 for values in fields.values()):
            raise ValueError
        view = fields.get("view", [""])[0]
        submission = fields.get("submission", [""])[0]
        if view not in ("", "times") or ("submission" in fields and not REQUEST.fullmatch(submission)):
            raise ValueError
        return view == "times", submission
    except ValueError as exc:
        raise APIError(400, "invalid_query", "Choose a date or run time matrix and an optional submission.") from exc


def activity_row(job):
    state = job["state"]
    if state == "unknown":
        status = "Connection unknown"
        if job["observed"]:
            status += " · last seen " + job["observed"]
    elif state == "completed":
        presentation = run_presentation(job)
        if presentation["complete"]:
            total, passed, _ = presentation["totals"]
            status = f"{passed:,} / {total:,} passed"
        else:
            status = presentation["label"]
    else:
        status = {"planned": "Queued", "error": "Needs attention", "preflighting": "Checking worker and sources",
                  "preflight_failed": "Preflight failed"}.get(state, state.capitalize())
    target = job["machine"]
    if job["slurm_job"]:
        target += " · Slurm " + job["slurm_job"]
    elif job.get("scheduler_job"):
        target += " · dTM task " + job["scheduler_job"]
    text = ", ".join(job["tests"])
    results = "—"
    if job["results"]:
        url = job["results"]
        progress = url.replace("/?run=", "/run-progress?run=", 1)
        results = (f'<a href="{escape(url, quote=True)}">Results</a> '
                   f'<a href="{escape(progress, quote=True)}">Run progress</a>')
    if job.get("baseline_comparison"):
        results += f' <a href="{escape(job["baseline_comparison"], quote=True)}">Baseline comparisons</a>'
    error = f'<small>{escape(job["error"])}</small>' if job["error"] else ""
    return (f'<tr><th scope="row">{escape(job["compiler"])}<small>{escape(text)}</small></th>'
            f'<td>{escape(target)}</td><td>{escape(status)}{error}</td><td>{results}</td></tr>')


def render_activity(jobs, submission, *, allow_dtm_cancel=False):
    if submission:
        selected = [job for job in jobs if job["id"] == submission]
    else:
        active = [job for job in jobs if job["state"] in ACTIVE]
        selected = active + [job for job in jobs if job["state"] not in ACTIVE][:max(0, 8 - len(active))]
    if not selected:
        return ""
    heading = "Submitted run" if submission else "Recent submissions"
    if submission and len(selected) > 1:
        heading = "Submitted runs"
    refresh = ' data-refresh="true"' if any(job["state"] in ACTIVE for job in selected) else ""
    rows = "".join(activity_row(job) for job in selected)
    actions = ""
    if allow_dtm_cancel and submission and any(
            job.get("target") == "java-dtm" and job["state"] in ACTIVE
            and not job.get("cancel_requested") for job in selected):
        actions = (f'<button type="button" data-dtm-cancel="{escape(submission, quote=True)}">'
                   'Cancel submission</button><span role="status" data-cancel-status></span>')
    return (f'<section class="panel matrix-activity"{refresh}><div class="panel-head"><h2>{heading}</h2>{actions}</div>'
            '<div class="table-scroll"><table class="run-matrix"><thead><tr>'
            '<th scope="col">Compiler and tests</th><th scope="col">Worker</th><th scope="col">Status</th>'
            f'<th scope="col">Run</th></tr></thead><tbody>{rows}</tbody></table></div></section>')


def render_matrix(template, sources, by_time=False, submission=""):
    unavailable, degraded = [], []
    columns, rows = matrix_rows(sources, by_time, unavailable, degraded)
    notices = "".join('<p class="notice" role="alert">' + escape(label)
                      + " is unavailable: " + escape(message) + ". Other retained results remain accessible.</p>"
                      for label, message in unavailable)
    notices += "".join('<p class="notice" role="alert">' + escape(label)
                       + " is read-only until unavailable evidence is restored.</p>" for label in degraded)
    dates = "" if by_time else ' aria-current="page"'
    times = ' aria-current="page"' if by_time else ""
    date_url = f"/run-matrix?submission={submission}" if submission else "/run-matrix"
    time_url = f"/run-matrix?view=times&amp;submission={submission}" if submission else "/run-matrix?view=times"
    choices = (f'<nav class="matrix-views" aria-label="Time columns"><a href="{date_url}"{dates}>By date</a>'
               f'<a href="{time_url}"{times}>By run time</a></nav>')
    template = template.replace("<!-- matrix-views -->", choices)
    if not rows:
        message = "No available results stores." if unavailable else "No runs are recorded in the configured stores."
        return template.replace("<!-- matrix -->", notices + f'<p class="notice">{message}</p>')
    seconds = defaultdict(int)
    if by_time:
        for day in columns:
            if day:
                seconds[day.replace(microsecond=0)] += 1

    def heading(day):
        if day is None:
            return "Undated"
        if not by_time:
            return day.isoformat()
        precision = "microseconds" if seconds[day.replace(microsecond=0)] > 1 else "seconds"
        return day.isoformat(sep=" ", timespec=precision)

    headings = "".join(f'<th scope="col">{heading(day)}</th>' for day in columns)
    body = []
    for campaign, source, prefix, cells in rows:
        body.append(f'<tr><th scope="row">{escape(campaign)}<small>{escape(source)}</small></th>'
                    + "".join(run_cell(cells.get(day), prefix) for day in columns) + "</tr>")
    table = ('<section class="panel"><div class="table-scroll"><table class="run-matrix">'
             f'<thead><tr><th scope="col">Test group</th>{headings}</tr></thead><tbody>{"".join(body)}</tbody>'
             '</table></div></section>')
    return template.replace("<!-- matrix -->", notices + table)
