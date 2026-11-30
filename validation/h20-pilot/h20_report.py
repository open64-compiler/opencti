"""Render local H20 attempt artifacts as a static results page."""
from html import escape
import json
from pathlib import Path
import re
import uuid

ARTIFACTS = (
    ("stdout.log", "Stdout"),
    ("stderr.log", "Stderr"),
    ("compare.results", "CTI marker"),
    ("reservation.json", "Reservation"),
)


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def row(attempt):
    metadata = read_json(attempt / "attempt.json")
    reservation = read_json(attempt / "reservation.json")
    request = read_json(attempt / "request.json")
    if not (metadata or reservation or request):
        return ""
    unit = metadata.get("unit", "CUDA/h20")
    state = reservation.get("state", "Pending or incomplete")
    allocation = reservation.get("allocation", "—")
    job = (reservation.get("slurm") or {}).get("job_id") or "—"
    verdict = "Incomplete"
    marker = attempt / "compare.results"
    if state == "completed" and allocation == "released":
        if marker.is_file() and all((attempt / name).is_file() for name, _ in ARTIFACTS):
            verdict = "Pass" if marker.stat().st_size == 0 else "Fail"
    elif state in {"failed", "timed_out", "cancelled"}:
        verdict = state.replace("_", " ").capitalize()

    timings = {}
    stdout = attempt / "stdout.log"
    if stdout.is_file():
        with stdout.open(errors="replace") as stream:
            for line in stream:
                match = re.fullmatch(r"(compile|execution)_wall_seconds=([0-9]+(?:\.[0-9]+)?)\n?", line)
                if match:
                    timings[match[1]] = match[2] + " s"
    links = " ".join(
        f'<a href="{attempt.name}/{name}">{label}</a>'
        for name, label in ARTIFACTS if (attempt / name).is_file()
    )
    cells = (unit, verdict, state, allocation, str(job),
             timings.get("compile", "—"), timings.get("execution", "—"))
    return "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in cells) + f"<td>{links}</td></tr>"


def write_report(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    rows = []
    for attempt in sorted(root.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
        if not attempt.is_dir() or attempt.is_symlink():
            continue
        try:
            if str(uuid.UUID(attempt.name)) != attempt.name:
                continue
        except ValueError:
            continue
        rows.append(row(attempt))

    content = "".join(rows) or '<tr><td colspan="8">No collected test attempts yet.</td></tr>'
    path = root / "index.html"
    path.write_text(f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenCTI H20 test results</title>
<style>
body {{ margin: 0; background: #f4f7f8; color: #182934; font: 15px system-ui, sans-serif; }}
main {{ max-width: 1200px; margin: 48px auto; padding: 0 24px; }}
h1 {{ font-size: clamp(26px, 4vw, 38px); margin: 0 0 22px; }}
.results {{ border: 1px solid #ccd8de; border-radius: 8px; overflow-x: auto; background: white; }}
table {{ border-collapse: collapse; width: 100%; text-align: left; }}
th, td {{ padding: 13px 15px; border-bottom: 1px solid #e4ebee; white-space: nowrap; }}
th {{ background: #e6eff2; }}
tr:last-child td {{ border-bottom: 0; }}
td a {{ color: #005f76; margin-right: 9px; }}
</style>
<main>
<h1>OpenCTI H20 test results</h1>
<div class="results">
<table aria-label="H20 test attempts">
<thead><tr>
<th scope="col">Unit</th><th scope="col">Result</th><th scope="col">Slurm state</th>
<th scope="col">Allocation</th><th scope="col">Job</th><th scope="col">Compile</th>
<th scope="col">Execution</th><th scope="col">Artifacts</th>
</tr></thead>
<tbody>{content}</tbody>
</table>
</div>
</main>
</html>
""", encoding="utf-8")
    return path
