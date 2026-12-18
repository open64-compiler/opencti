"""Read-only Classic case details and inline file previews for the summary log."""

from dataclasses import dataclass
from html import escape
import os
from pathlib import Path
import re
from urllib.parse import quote

from cti import classic_details as details
from lib.classic_log_page import link, preview_count
from lib.classic_navigation import destination
from lib.cti_artifact_cgi import MAX_BYTES, artifact_fd


def artifact_path(path, roots):
    """Allow source links across configured roots. Open the target without following links."""
    target = path.resolve()
    for root in roots:
        resolved = root.resolve()
        if resolved != Path(resolved.anchor) and resolved in target.parents:
            return root / target.relative_to(resolved)
    raise PermissionError("Artifact outside the configured directories")


@dataclass(frozen=True)
class RemasterTarget:
    diff: str
    missing: str
    parent: str


def remaster_targets(log, stem, suffixes, working, sources):
    """Use the same saved file roles for rendering and validating a single-case POST."""
    if suffixes["out"] == suffixes["err"]:
        return {}  # The two artifacts cannot be distinguished safely.
    files = {path.name for path in working}
    links = {path.name: path for path in sources}
    targets = {}
    for kind, suffix in suffixes.items():
        base = f"{stem}.{suffix}"
        diff, master = base + ".diff", base + ".master"
        parent = missing = ""
        if master in links:
            try:
                target = artifact_path(links[master], log.roots)
                parent = str(target.parent) + "/"
                if not target.exists():
                    missing = master
            except (OSError, RuntimeError):
                continue
        targets[kind] = RemasterTarget(diff if diff in files else "", missing, parent)
    return targets


def case_layout(log, test):
    if not test or test not in log.cases:
        raise ValueError("Select a test from this log.")
    work = Path(log.header.get("TEST_WORK_DIR", ""))
    if not work.is_absolute() or ".." in work.parts or not details.within(work, log.roots):
        raise PermissionError("Work directory unavailable")
    roots = [root.resolve() for root in log.roots]
    if any(root == Path(root.anchor) for root in roots):
        raise PermissionError("Configure specific artifact directories.")
    if not details.within(work.resolve(), roots):
        raise PermissionError("Work directory unavailable")
    directory, stem, extensions = details.case_layout(work, test, roots)
    suffixes = details.master_suffixes(directory, stem, roots)
    working, sources = details.inventory(directory, stem, extensions, roots, suffixes=suffixes)
    targets = remaster_targets(log, stem, suffixes, working, sources)
    return directory, stem, working, sources, targets


def host(directory, stem, roots):
    for suffix in (".compile.sh", ".iter_1.compile.sh"):
        try:
            with artifact_fd(artifact_path(directory / (stem + suffix), roots), roots) as (fd, _):
                match = re.search(rb"# hostinfo: (\S+)", os.pread(fd, details.PREVIEW_LIMIT, 0))
        except (OSError, RuntimeError):
            continue
        if match:
            return match[1].decode("utf-8", errors="replace")
    return ""


def file_links(files, stem):
    # Session decoration must never turn a local jump into a Terminal launch.
    return " ".join(f'<a href="#{quote(path.name)}" data-cti-session="details">'
                    f'{escape(path.name.removeprefix(stem + "."))}</a>' for path in files)


def controls(kind, master_dir):
    return (f'<input type="submit" name="remaster_{kind}" value="remaster this test to accept these differences"> or '
            f'<input type="submit" name="alt_master_{kind}" value="add / update an alternate master at"> '
            f'<input name="path_alt_master_{kind}" value="{escape(master_dir)}" size="80" maxlength="180" '
            f'placeholder="Specify a fully qualified path name for the alternate master">')


def preview(path, roots, count, limit):
    target = artifact_path(path, roots)
    with artifact_fd(target, roots) as (fd, info):
        if info.st_size > MAX_BYTES:
            return "<p>File exceeds the 8 MiB viewer limit.</p>", 0
        size = min(info.st_size, limit)
        split = size < info.st_size
        if split:
            half = size // 2
            head = os.pread(fd, size - half, 0)
            tail = os.pread(fd, half, info.st_size - half)
        else:
            head, tail = os.pread(fd, size, 0), b""
    if b"\0" in head or b"\0" in tail:
        return "<p>Binary file. Preview unavailable.</p>", size
    view = link("get-file.cgi", "View full file", native=destination("file", target), file=target)
    if not size and split:
        return f"{view} (preview limit reached)", 0
    if count:
        lines = head.splitlines(keepends=True)
        if split or len(lines) > count:
            end = tail.splitlines(keepends=True) if split else lines
            last = count // 2
            head = b"".join(lines[:count - last])
            tail = b"".join(end[-last:]) if last else b""
            split = True
    html = escape(head.decode("utf-8", errors="replace"))
    if split:
        html += "\n. . . file truncated . . .\n" + escape(tail.decode("utf-8", errors="replace"))
    return f"{view}<pre><code>{html}</code></pre>", size


def files(log, working, sources, count, *, params=None, targets=None):
    inline = params is None
    budget = details.PREVIEW_LIMIT if inline else MAX_BYTES
    diffs = {target.diff: kind for kind, target in (targets or {}).items() if target.diff}
    missing = {target.missing: kind for kind, target in (targets or {}).items() if target.missing}
    for path in dict.fromkeys(working + sources):
        name = path.name
        # Old links used a per-file numeric query field to expand or collapse.
        expanded = inline or params.get(name, "") in ("", "1" if path in sources else "0")
        anchor = "" if inline else f' id="{escape(name)}"'
        yield f'<details{anchor}{" open" if expanded else ""}><summary><b>{escape(name)}:</b></summary>'
        if name in diffs:
            kind = diffs[name]
            yield controls(kind, targets[kind].parent)
        try:
            content, size = preview(path, log.roots, count, min(budget, details.PREVIEW_LIMIT))
        except FileNotFoundError:
            yield "<p>No such file or directory.</p>"
            if name in missing:
                yield (f'<input type="submit" name="master_{missing[name]}" '
                       'value="use current output file to create the master">')
        except (OSError, RuntimeError):
            yield "<p>File unavailable.</p>"
        else:
            budget -= size
            yield content
        yield "</details>\n"


def inline_details(log, test, count):
    try:
        _, _, working, sources, _ = case_layout(log, test)
    except (OSError, ValueError, RuntimeError):
        return "<p>Test directory unavailable.</p>"
    return "".join(files(log, working, sources, count))


def render(log, params):
    test = params.get("arg", "")
    count = preview_count(params.get("details"))
    directory, stem, working, sources, targets = case_layout(log, test)
    master_dir = next((target.parent for target in targets.values() if target.parent), "")
    view = log.header.get("VIEW", "")
    options = log.header.get("OPTIONS_FILE", "")
    bucket = link("get-options-file.cgi", options, native=destination("options", options),
                  file=options, view=view) if options else ""
    summary = link("get-log-file.cgi", log.path, native=destination("log", log.path), log=log.path)
    if directory.is_dir():
        cores, limited = details.core_files(directory, stem)
        listing = "Core files: " + escape(" ".join(sorted(cores))) if cores else "No core dumped."
        if limited:
            listing += "\nCore search stopped at the directory scan limit."
    else:
        listing = "Test directory unavailable."
    header = f"""<pre><code>Working files: {file_links(working, stem)}
Source  files: {file_links(sources, stem)}

Test:     <b>{escape(test)}</b>
Log file: {summary}
Work dir: {escape(str(directory))}
Bucket:   {bucket}
View:     {escape(view)}
Host:     {escape(host(directory, stem, log.roots))}

{listing}
</code></pre>"""
    if review := destination("remaster", log.path):
        return header + link(review, "Review baseline promotion") + "".join(
            files(log, working, sources, count, params=params))
    fields = {"log": str(log.path), "revision": log.revision, "test": test, "view": view,
              "work_dir": str(directory), "master_dir": master_dir,
              "cti_groups": log.header.get("CTI_GROUPS", ""),
              "scm": log.header.get("REPOSITORY_TYPE", os.environ.get("REPOSITORY_TYPE", ""))}
    hidden = "".join(f'<input type="hidden" name="{key}" value="{escape(value)}">' for key, value in fields.items())
    body = "".join(files(log, working, sources, count, params=params, targets=targets))
    return f'{header}<form method="post" action="chk_test_errors.cgi" name="remaster">{hidden}{body}</form>'
