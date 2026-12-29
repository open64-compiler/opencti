"""Render Classic rerun and manual remaster forms from a checked summary log."""
from html import escape
from http.cookies import CookieError, SimpleCookie
from io import StringIO
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlencode

from cti.classic_schedules import TOTALS
from lib.classic_data import classic_environment, perl_truth
from lib.classic_log_page import case_link, header_line, link, metadata, show_limit
from lib.cti_artifact_cgi import MAX_BYTES
from lib.cti_dashboard_metadata import failure_codes

ROOT = Path(__file__).resolve().parents[1]
SELECTION_SCRIPT = """<script>
(() => {
    const form = document.currentScript.closest("form");
    const sections = new Map();
    const failures = [];
    for (const box of form.querySelectorAll("input[data-section]")) {
        const id = box.dataset.section;
        if (!sections.has(id)) sections.set(id, []);
        sections.get(id).push(box);
        if (box.hasAttribute("data-failure")) failures.push(box);
    }
    const masters = new Map();
    for (const box of form.querySelectorAll("input[data-group]"))
        masters.set(box, sections.get(box.dataset.group) || []);
    for (const box of form.querySelectorAll("input[data-all-failures]"))
        masters.set(box, failures);
    function sync() {
        for (const [master, boxes] of masters) {
            master.disabled = boxes.length === 0;
            master.checked = boxes.length > 0 && boxes.every(box => box.checked);
            master.indeterminate = !master.checked && boxes.some(box => box.checked);
        }
    }
    form.addEventListener("change", ({target}) => {
        if (target.type !== "checkbox") return;
        for (const box of masters.get(target) || []) box.checked = target.checked;
        sync();
    });
    sync();
})();
</script>"""
MANUAL = """<h3>Manual Remastering</h3>
<form method="post" name="remaster">
<label>Please input the full path name of your log file<br>
<input type="text" name="log" size="120"></label><br><br>
<input type="submit" name="submit" value="Get log file"></form>"""


def mail_cookie():
    cookies = SimpleCookie()
    try:
        cookies.load(os.environ.get("HTTP_COOKIE", ""))
        field = cookies.get("send_log_ck")
        value = unquote(field.value, errors="strict") if field else ""
    except (CookieError, UnicodeError):
        return ""
    return value if len(value) <= 80 and value.isprintable() else ""


def controls(log, action, params):
    def field(name, default="", size=20, limit=80):
        value = escape(params.get(name, default))
        return f'<input type="text" name="{name}" value="{value}" size="{size}" maxlength="{limit}">'

    result = {"SEND_LOG": field("send_log", mail_cookie())}
    if action == "remaster":
        result["SEND_LOG"] += ('\n# YOUR_USERID --> ' + field("userid", size=10, limit=20)
                               + '\n# COMMENT     --> ' + field("comment", size=80, limit=160))
    else:
        # Keep the slash/hash suffix visible, outside the editable pool name.
        pool = log.header.get("DTM_POOL", "")
        name = re.split(r"[/#]", pool, maxsplit=1)[0]
        result["DTM_POOL"] = field("dtm_pool", name) + escape(pool[len(name):])
        result["VIEW"] = field("run_view", log.header.get("VIEW", ""))
        result["WRKROOT"] = field("run_wrkroot", log.header.get("WRKROOT", ""))
    return result


def summary_rows(log, action, params, codes):
    limit = show_limit(params)
    more = link("?" + urlencode({**params, "log": log.path, "show": "all"}), "show=all")
    checked = perl_truth(params.get("ALL"))
    edits = controls(log, action, params)
    # A shortened header must still let the operator enter the required comment and ID.
    if "SEND_LOG" not in log.header:
        yield "# SEND_LOG    --> " + edits.pop("SEND_LOG")

    number = section = 0
    for line in log.text.splitlines():
        setting = re.match(r"^(?:# )?(\w+)\s*-->\s*", line)
        if setting and setting[1] in edits and setting[1] in log.header:
            yield escape(setting[0]) + edits.pop(setting[1])
        elif TOTALS.match(line):
            yield (escape(line) + '     <label><input type="checkbox" data-all-failures>'
                   ' check/uncheck all failures</label>')
        elif re.fullmatch(r"# Total Number of (.+?) =\s*\d+\s*", line):
            number = 1  # Classic includes the heading in each group's diagnostic counter.
            # Distinct sections can share a short result code (CF, PE or UNK).
            section += 1
            yield (escape(line) + f'     <label><input type="checkbox" data-group="{section}">'
                   ' check/uncheck group</label>')
        elif (test := line.strip()) in log.cases:
            number += 1
            if number == limit:
                yield f"[ No more attempts to look up the error messages. Use {more} to get all the error messages. ]"
            code = codes.get(log.cases[test]) or "UNK"
            name = f"ck_{code}_{test}"
            # Legacy CGI checkboxes have an empty value. A supplied field overrides ALL.
            failure = log.cases[test].casefold() != "passes"
            selected = params[name] == "" if name in params else checked and failure
            mark = ' checked="checked"' if selected else ""
            kind = " data-failure" if failure else ""
            box = (f'<input type="checkbox" name="{escape(name)}" value="" aria-label="{escape(test)}"'
                   f' data-section="{section}"{kind}{mark}>')
            yield box + case_link(log, test, limit is None or number < limit)
        else:
            yield header_line(log, line)


def render(log, action, params):
    if log is None and action == "remaster":
        return MANUAL
    env = classic_environment(ROOT)
    codes = failure_codes(Path(env["CTI_HOME"]) / "conf/TestResultTypes.conf")
    hidden = {
        "log": str(log.path), "revision": log.revision, "view": log.header.get("VIEW", ""),
        "scm": log.header.get("REPOSITORY_TYPE") or env.get("REPOSITORY_TYPE", ""),
        "cti_groups": log.header.get("CTI_GROUPS", ""), "dir": log.header.get("TEST_WORK_DIR", ""),
    }
    body = StringIO()
    body.write(metadata(log) + f'<form method="post" name="CTI {action}">')
    for name, value in hidden.items():
        body.write(f'<input type="hidden" name="{name}" value="{escape(value)}">')
    body.write("<pre><code>")
    remaining = 4 * MAX_BYTES
    for row in summary_rows(log, action, params, codes):
        remaining -= len(row.encode()) + 1
        if remaining < 0:
            # A truncated form would silently omit cases when selecting the entire group.
            raise ValueError("The complete selection form exceeds the display limit.")
        body.write(row + "\n")
    body.write(f'</code></pre><input type="submit" name="submit" value="Start {action}"> '
               '<input type="submit" name="submit" value="Preview it !">' + SELECTION_SCRIPT + '</form>')
    return body.getvalue()
