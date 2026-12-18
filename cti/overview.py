"""Compare retained Test Manager results across the selected local stores."""

from collections import defaultdict
from html import escape
from http import HTTPStatus
from urllib.parse import parse_qs, urlencode

from .api import APIError
from .records import canonical

TRENDS = {
    "regression": "Regression", "fixed": "Fixed", "changed": "Changed failure",
    "failing": "Still failing", "passing": "Still passing", "first": "First result",
    "incomparable": "No comparable run",
    "incomplete": "Incomplete", "recorded": "Recorded only", "unrun": "No result",
}
PAGE_SIZE = 50


def completed(result, run, group):
    return (result["status"] in {"passed", "failed"} and run.get("state") == "completed"
            and run.get("normalization") != "unreconciled" and group not in {"controls", "evidence"})


def transition(latest, previous):
    if latest["status"] != previous["status"]:
        return "regression" if latest["status"] == "failed" else "fixed"
    if latest["status"] == "passed":
        return "passing"
    tag, old_tag = latest.get("raw_tag"), previous.get("raw_tag")
    return "changed" if tag and old_tag and tag != old_tag else "failing"


def comparison_snapshot(catalog):
    campaigns, runs, attempts = (catalog.items[kind] for kind in ("campaign", "run", "attempt"))
    by_campaign = defaultdict(list)
    by_test = defaultdict(list)
    for run in runs.values():
        by_campaign[run["campaign_id"]].append(run)
    run_order = {}
    for group in by_campaign.values():
        # Legacy imports supply display order. Local stores otherwise record run creation order.
        if all(isinstance(run.get("order"), int) for run in group):
            group.sort(key=lambda run: run["order"])
        run_order.update((run["id"], index) for index, run in enumerate(group))

    tests = dict(catalog.test_labels)
    for attempt_id in catalog.original_attempts:
        attempt = attempts[attempt_id]
        run = runs[attempt["run_id"]]
        campaign = attempt["campaign_id"]
        test = catalog.logical_test(attempt)
        scope, _ = catalog.comparison_scopes.get(run["id"], ((), None))
        if test != attempt["test"]:
            tests.pop((campaign, attempt["test"]), None)
        key = campaign, test
        tests.setdefault(key, test)
        if attempt.get("launch_comparison"):
            scope, groups = [attempt["launch_comparison"]], None
        else:
            groups = run.get("test_groups")
        comparison = canonical([scope, groups, attempt.get("baseline_id"), attempt.get("target"),
                                attempt.get("test_scope"), bool(attempt.get("expected_rejection"))])
        by_test[key].append((run, attempt, comparison))

    rows = []
    regressions = defaultdict(set)
    regression_predecessors = defaultdict(set)
    for key, label in tests.items():
        campaign = campaigns[key[0]]
        group = campaign.get("group")
        history = sorted(by_test[key], key=lambda observation: run_order[observation[0]["id"]])
        latest = previous = None
        trend = "unrun"
        earlier = {}
        for position, (run, latest, scope) in enumerate(history):
            previous = earlier.get(scope)
            if completed(latest, run, group):
                if previous:
                    trend = transition(latest, previous)
                else:
                    trend = "incomparable" if position else "first"
                if trend == "regression":
                    regressions[run["id"]].add(latest["id"])
                    regression_predecessors[run["id"]].add(previous["run_id"])
                earlier[scope] = latest
            elif group in {"controls", "evidence"} or run.get("state") in {"captured", "retained", "characterized"}:
                trend = "recorded"
            else:
                trend = "incomplete"
        rows.append((key[1], label, campaign["label"], trend, latest, previous))
    return rows, regressions, regression_predecessors


def query_options(query, source_count):
    try:
        fields = parse_qs(query, keep_blank_values=True, max_num_fields=4)
        if set(fields) - {"q", "source", "trend", "page"} or any(len(values) != 1 for values in fields.values()):
            raise ValueError
        values = {name: items[0] for name, items in fields.items()}
        search = values.get("q", "").strip()
        source, trend = values.get("source", ""), values.get("trend", "")
        page = int(values.get("page", "1"))
        if (len(search) > 200 or (source and source != "catalog" and source not in map(str, range(source_count)))
                or (trend and trend not in TRENDS) or page < 1):
            raise ValueError
        return search, source, trend, page
    except ValueError as error:
        raise APIError(HTTPStatus.BAD_REQUEST, "invalid_query", "Invalid all-tests filter") from error


def attempt_cell(attempt, catalog, prefix):
    if attempt is None:
        return '<td class="muted">—</td>'
    run = catalog.items["run"][attempt["run_id"]]
    link = f'{prefix}/?run={run["id"]}#attempt-{attempt["id"]}'
    status = escape(attempt["status"].replace("_", " ").capitalize())
    tag = attempt.get("raw_tag")
    verdict = status + (" · " + escape(tag) if tag else "")
    title = escape(run["label"])
    if run.get("started_at"):
        title += " · " + escape(run["started_at"])
    triage = (f' · <a href="{prefix}/triage?attempt={attempt["id"]}">Triage</a>'
              if attempt["status"] == "failed" else "")
    return f'<td><a href="{link}" title="{title}">{verdict}</a>{triage}<small>{escape(run["label"])}</small></td>'


def render(template, sources, options, inventory, tests):
    search, source, trend, page = options

    def href(**changes):
        fields = {"q": search, "source": source, "trend": trend, **changes}
        return "/all-tests?" + escape(urlencode({key: val for key, val in fields.items() if val}))

    def option(value, label, selected):
        selection = " selected" if value == selected else ""
        return f'<option value="{value}"{selection}>{escape(label)}</option>'

    rows = []
    matched = set()
    with_history = set()
    unavailable = [(label, reason) for index, label, reason in inventory.unavailable
                   if not source or source == str(index)]
    totals = dict.fromkeys(TRENDS, 0)
    priority = {key: index for index, key in enumerate(TRENDS)}
    folded = search.casefold()
    by_id = {test["id"]: test for test in tests}

    for index, label, catalog in inventory.views:
        for test, title, campaign, change, latest, prior in catalog.test_history:
            with_history.add(test)
            if source and source != str(index):
                continue
            entry = by_id[test]
            if folded not in f"{test} {entry['label']} {entry['group']} {title} {campaign} {label}".casefold():
                continue
            matched.add(test)
            totals[change] += 1
            if not trend or trend == change:
                rows.append((entry, title, campaign, change, latest, prior, label, index, catalog))

    if source in ("", "catalog"):
        for test, entry in by_id.items():
            if test in with_history or folded not in f"{test} {entry['label']} {entry['group']}".casefold():
                continue
            matched.add(test)
            totals["unrun"] += 1
            if not trend or trend == "unrun":
                rows.append((entry, entry["label"], entry["group"], "unrun", None, None, "Catalog", None, None))

    rows.sort(key=lambda row: (priority[row[3]], row[1].casefold(), row[0]["id"], row[2].casefold(), row[7] or 0))
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    table = []
    for entry, title, campaign, change, latest, prior, label, index, catalog in rows[start:start + PAGE_SIZE]:
        prefix = f"/sources/{index}" if index else ""
        submit = "/launch?" + escape(urlencode({"test": entry["id"]}))
        status = "Selectable plans available" if entry["choices"] else "No selectable plan"
        table.append(f'<tr data-test-id="{escape(entry["id"], quote=True)}"><th scope="row">{escape(title)}'
                     f'<small>{escape(campaign)} · {escape(label)} · {status} · <a href="{submit}">Submission options</a></small></th>'
                     + attempt_cell(latest, catalog, prefix) + attempt_cell(prior, catalog, prefix)
                     + f'<td><span class="trend {change}">{TRENDS[change]}</span></td></tr>')
    if not table:
        message = "Results unavailable for the selected stores." if unavailable else "No tests match these filters."
        table.append(f'<tr><td colspan="4">{message}</td></tr>')
    links = []
    if page > 1:
        links.append(f'<a href="{href(page=page - 1)}">Previous page</a>')
    if page < pages:
        links.append(f'<a href="{href(page=page + 1)}">Next page</a>')
    summary = [("", "Tests", len(matched)), ("regression", "Regressions", totals["regression"]),
               ("fixed", "Fixed", totals["fixed"]), ("changed", "Changed failures", totals["changed"])]
    return template.replace("<!-- overview -->", "".join((
        *(f'<p class="notice" role="alert">{escape(label)} is unavailable: {escape(message)}. '
          'Unavailable history is omitted. Catalog registrations remain visible.</p>' for label, message in unavailable),
        '<div class="overview-stats" aria-label="Test totals">',
        *(f'<a class="overview-stat {key}" href="{href(trend=key)}"><strong>{count:,}</strong>{title}</a>'
          for key, title, count in summary),
        '</div><section class="panel" aria-labelledby="overview-heading">',
        f'<div class="panel-head"><h2 id="overview-heading">Tests</h2><span>{len(rows):,} catalog or history rows</span></div>',
        '<form class="filters" action="/all-tests" method="get">',
        '<div class="field search"><label for="test-search">Search tests or campaigns</label>',
        f'<input id="test-search" name="q" type="search" maxlength="200" value="{escape(search)}"></div>',
        '<div class="field"><label for="test-source">Results store</label><select id="test-source" name="source">',
        option("", "All stores and registrations", source),
        option("catalog", "Registrations outside result stores", source),
        *(option(str(index), label, source) for index, (label, _) in enumerate(sources)),
        '</select></div><div class="field"><label for="test-trend">Change</label><select id="test-trend" name="trend">',
        option("", "All changes", trend),
        *(option(key, label, trend) for key, label in TRENDS.items()),
        '</select></div><button type="submit">Apply filters</button></form>',
        '<div class="table-scroll"><table class="overview-table"><thead><tr><th scope="col">Test</th>',
        '<th scope="col">Latest result</th><th scope="col">Previous comparable result</th>',
        '<th scope="col">Change</th></tr></thead><tbody>', *table, '</tbody></table></div>',
        f'<nav class="pagination" aria-label="Test pages">Page {page:,} of {pages:,}', *links, '</nav></section>',
    )))
