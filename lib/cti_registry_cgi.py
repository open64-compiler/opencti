"""Render the legacy dashboard's read-only config references."""

from html import escape
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cti.registries import REGISTRIES, registry

VARIABLE = re.compile(r"\${([A-Za-z_]\w*)}|\$([A-Za-z_]\w*)")
TITLES = {"options": "CTI Test-level customizable options", "results": "CTI test result types"}
HEADINGS = {"options": ("Option", "Description"), "results": ("Tag", "Log msg", "Properties", "Description")}
DESCRIPTIONS = {
    "options": "These options can be set on the TM command line, in the environment or an options file, "
               "and in a group, unit or test tmconfig. Some options apply to specific drivers.",
    "results": "The tag appears in the test's .result file. The log message appears in the run log. "
               "Properties and descriptions explain how the result is classified.",
}
OPTION_GROUPS = {
    "saved": "CTI saves these additional variables in the test's .env file for reruns.",
    "unsaved": "CTI excludes these variables from saved .env files.",
}


def conf_directory():
    if "CTI_HOME" in os.environ:
        location = os.environ["CTI_HOME"]
    else:
        location = str(ROOT)
        for line in (ROOT / "lib/CTI_global.env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key == "CTI_HOME" and value != "{CONFIGURE_ctihome}":
                location = VARIABLE.sub(lambda match: os.environ.get(match[1] or match[2], ""),
                                        value.strip().strip('"'))
                break
    if not Path(location).is_absolute():
        raise ValueError("CTI_HOME must be an absolute path")
    return Path(location) / "conf"


def render(name, data):
    fields = REGISTRIES[name][1]
    rows = []
    for index, entry in enumerate(sorted(data["entries"], key=lambda row: row["key"]), 1):
        display = {**entry, "properties": entry.get("properties") or "n/a"}
        cells = "".join(f"<td>{escape(display[field])}</td>" for field in fields)
        rows.append(f'<tr><td align="right">{index}</td>{cells}</tr>')
    labels = "".join(f'<th scope="col">{title}</th>' for title in ("#", *HEADINGS[name]))
    sections = [f"<p>{DESCRIPTIONS[name]}</p>"]
    sections.extend(f'<p>Line {issue["line"]} could not be parsed. <code>{escape(issue["text"])}</code></p>'
                    for issue in data["issues"])
    sections.append(f'<table border="2" width="100%"><thead><tr>{labels}</tr></thead>'
                    f'<tbody>{"".join(rows)}</tbody></table>')
    for kind, description in OPTION_GROUPS.items():
        if kind in data:
            entries = " ".join(dict.fromkeys(data[kind]))
            sections.append(f"<h2>CTI {kind.capitalize()} options</h2><p>{description}</p>"
                            f'<p id="{kind}-options">{escape(entries)}</p>')
    return "\n".join(sections)


def main(name):
    title = TITLES[name]
    try:
        body = render(name, registry(name, conf=conf_directory()))
    except (OSError, ValueError) as exc:
        print(f"{title}: {exc}", file=sys.stderr)
        print("Status: 500 Internal Server Error")
        body = "<p>The CTI configuration could not be read. Check the web server log.</p>"
    print("Content-Type: text/html; charset=utf-8\n")
    print(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
          f'<link rel="stylesheet" href="../css/homepages-v5.css"></head><body><h1>{title}</h1>'
          f"{body}</body></html>")
