"""Read the checked-in Test Manager option and result registries."""

from html import escape
from pathlib import Path
import re

CONF = Path(__file__).resolve().parents[1] / "conf"
REGISTRIES = {"options": ("TestLevelCustomizableOptions.conf", ("key", "description")),
              "results": ("TestResultTypes.conf", ("key", "label", "properties", "description"))}
KEY = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


def registry(name, *, conf=None):
    def lines(filename):
        if conf is None:
            return (CONF / filename).read_text(encoding="utf-8").splitlines()
        from lib.cti_artifacts import read_artifact_bytes
        directory = Path(conf)
        try:
            raw, _ = read_artifact_bytes(directory / filename, (directory,))
            return raw.decode("utf-8").splitlines()
        except (OSError, OverflowError, UnicodeError) as exc:
            raise ValueError(f"Cannot read {filename} from --classic-registry-dir") from exc

    filename, fields = REGISTRIES[name]
    records, issues = [], []
    existing = set()
    for line, raw in enumerate(lines(filename), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        columns = [part.strip() for part in raw.split("@", len(fields) - 1)]
        if name == "results" and len(columns) == 3:
            columns.insert(2, "n/a")
        if name == "results" and len(columns) == 4 and not columns[2]:
            columns[2] = "n/a"
        key = columns[0]
        if len(columns) != len(fields) or not KEY.fullmatch(key) or key in existing:
            issues.append({"line": line, "text": raw})
            continue
        existing.add(key)
        records.append(dict(zip(fields, columns)))
    data = {"file": filename, "entries": records, "issues": issues}
    if name == "options":
        for kind in ("saved", "unsaved"):
            values = lines(f"{kind.capitalize()}Options.conf")
            data[kind] = sorted(line.strip() for line in values if line.strip() and not line.lstrip().startswith("#"))
    return data


def render_registry(name, data=None):
    if data is None:
        data = registry(name)
    fields = REGISTRIES[name][1]
    headings = "".join(f'<th scope="col">{field.capitalize()}</th>' for field in fields)
    rows = []
    for entry in data["entries"]:
        cells = "".join(f'<td>{escape(entry[field])}</td>' for field in fields[1:])
        rows.append(f'<tr><th scope="row"><code>{escape(entry["key"])}</code></th>{cells}</tr>')
    issues = "".join(f'<p class="notice">Line {issue["line"]} could not be parsed. <code>{escape(issue["text"])}</code></p>'
                     for issue in data["issues"])
    groups = "".join(f'<div class="notice"><h3>{kind.capitalize()} options</h3><p>{escape(" · ".join(data[kind]))}</p></div>'
                     for kind in ("saved", "unsaved") if kind in data)
    return (f'<section class="panel" id="{name}"><div class="panel-head"><h2>{name.capitalize()}</h2>'
            f'<span>{data["file"]} · {len(rows)} entries</span></div>{issues}'
            f'<div class="table-scroll"><table class="registry-table"><thead><tr>{headings}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>{groups}</section>')
