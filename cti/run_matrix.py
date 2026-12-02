"""Render the most recent retained run per group and local calendar date."""

from collections import defaultdict
from datetime import datetime
from html import escape
from urllib.parse import quote

DATE_COLUMNS = 7


def started_at(run):
    timestamp = run.get("started_at")
    if not timestamp:
        return None
    try:
        recorded = datetime.fromisoformat(timestamp.removesuffix("Z") + ("+00:00" if timestamp.endswith("Z") else ""))
    except ValueError:
        try:
            return datetime.strptime(timestamp, "%a %b %d %H:%M:%S %Y")
        except ValueError:
            return None
    return recorded.astimezone().replace(tzinfo=None) if recorded.tzinfo else recorded


def matrix_rows(sources, by_time=False):
    dates = set()
    undated = False
    rows = []
    for index, (source, load) in enumerate(sources):
        catalog = load()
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
            order = (when or datetime.min, run.get("order", 0), sequence)
            regressed = catalog.run_regressions.get(run["id"], ())
            cells = campaigns[run["campaign_id"], groups, None]
            if day not in cells or cells[day][0] < order:
                cells[day] = (order, run, len(regressed))
            if len(groups) > 1:
                for group in groups:
                    cells = campaigns[run["campaign_id"], groups, group]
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
        for (key, groups, group), cells in campaigns.items():
            if cells:
                label = " + ".join(groups) if groups else catalog.items["campaign"][key]["label"]
                rows.append((group or label, f"{source} · {label}" if group else source, prefix, cells))
    columns = sorted(dates)[-DATE_COLUMNS:]
    if undated:
        columns.append(None)
    return columns, sorted(rows, key=lambda row: (row[0].casefold(), row[1].casefold()))


def run_cell(cell, prefix):
    if cell is None:
        return '<td class="muted"><span aria-label="No recorded run">—</span></td>'
    order, run, regressions = cell
    status = run.get("state", "unknown")
    totals = run.get("totals")
    result = escape(status.replace("_", " ").capitalize())
    style = "pending"
    url = f'{prefix}/?run={run["id"]}'
    if run.get("test_group"):
        url += "&amp;test_group=" + quote(run["test_group"], safe="")
    attributes = ""
    if (status == "completed" and run.get("normalization") != "unreconciled" and isinstance(totals, list)
            and len(totals) == 3 and all(type(value) is int and value >= 0 for value in totals)
            and totals[0] == totals[1] + totals[2]):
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
    return f'<td class="{style}"><a href="{url}"{attributes} title="{escape(run["label"])}">{result}</a><small>{escape(detail)}</small></td>'


def render_matrix(template, sources, by_time=False):
    columns, rows = matrix_rows(sources, by_time)
    dates = "" if by_time else ' aria-current="page"'
    times = ' aria-current="page"' if by_time else ""
    choices = (f'<nav class="matrix-views" aria-label="Time columns"><a href="/run-matrix"{dates}>By date</a>'
               f'<a href="/run-matrix?view=times"{times}>By run time</a></nav>')
    template = template.replace("<!-- matrix-views -->", choices)
    if not rows:
        return template.replace("<!-- matrix -->", '<p class="notice">No runs are recorded in the configured stores.</p>')
    headings = "".join(f'<th scope="col">{day.isoformat(sep=" ", timespec="seconds") if by_time else day.isoformat()}</th>'
                       if day else '<th scope="col">Undated</th>' for day in columns)
    body = []
    for campaign, source, prefix, cells in rows:
        body.append(f'<tr><th scope="row">{escape(campaign)}<small>{escape(source)}</small></th>'
                    + "".join(run_cell(cells.get(day), prefix) for day in columns) + "</tr>")
    table = ('<section class="panel"><div class="table-scroll"><table class="run-matrix">'
             f'<thead><tr><th scope="col">Test group</th>{headings}</tr></thead><tbody>{"".join(body)}</tbody>'
             '</table></div></section>')
    return template.replace("<!-- matrix -->", table)
