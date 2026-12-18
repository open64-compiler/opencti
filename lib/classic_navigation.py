"""Private link lookup for the remaining Classic forms. No HTTP file selection."""

from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cti.classic_navigation import SCHEMA, link_key
from cti.classic_failures import load_links
from cti.classic_schedules import iter_summary_failures
from lib.cti_artifacts import artifact_fd
from tools.cti_session.dashboard import link as terminal_link


@lru_cache(maxsize=1)
def index(filename):
    try:
        data = json.loads(Path(filename).read_bytes())
        if isinstance(data, dict) and data.get("schema") == SCHEMA and isinstance(data.get("links"), dict):
            return data["links"]
    except (OSError, ValueError):
        pass
    return {}


def destination(role, path, test=""):
    filename = os.getenv("OPENCTI_NAVIGATION_FILE")
    if filename:
        value = index(filename).get(link_key(role, path, test))
        if isinstance(value, str) and re.fullmatch(r"""https?://[^\s<>"'\\]+""", value):
            return value
    return None


def hashed_lines(stream, size, digest):
    """Hash the original bytes and feed complete summary records to the parser."""
    continuation = False
    while size:
        part = stream.readline(min(size, 64 * 1024))
        if not part:
            raise OSError("Truncated Classic summary")
        size -= len(part)
        digest.update(part)
        more = size > 0 and not part.endswith(b"\n")
        if not continuation:
            if more:
                # Never interpret fragments of a huge diagnostic as a section
                # or a case. Count a non-comment as a single unmatchable row.
                yield "#" if part.lstrip().startswith(b"#") else "\0"
            else:
                yield part.rstrip(b"\r\n").decode("utf-8", errors="replace")
        continuation = more


def verified_cases(path, candidates):
    """Check only catalogued failures, independently of the artifact viewer limit."""
    digest = sha256()
    with artifact_fd(path, (path.parent,)) as (fd, info):
        with os.fdopen(fd, "rb", closefd=False) as stream:
            lines = hashed_lines(stream, info.st_size, digest)
            found = {test for test, _ in iter_summary_failures(lines) if test in candidates and "\0" not in test}
        if not os.path.samestat(info, path.lstat()):
            raise OSError("Replaced Classic summary")
    return digest.hexdigest(), found


@lru_cache(maxsize=1)
def terminals():
    """One request, one private catalog and one identity check per distinct log."""
    catalog = os.getenv("CTI_SESSION_LINKS_FILE")
    origin = os.getenv("OPENCTI_LINK_ORIGIN")
    if not catalog or not origin or not origin.startswith(("https://", "http://")):
        return {}
    try:
        bindings = load_links(Path(catalog), origin)
    except (ValueError, OSError, TypeError):
        return {}
    by_log, result = {}, {}
    for (path, test), binding in bindings.items():
        by_log.setdefault(path, {})[test] = binding
    for path, candidates in by_log.items():
        try:
            digest, found = verified_cases(Path(path), candidates)
        except (ValueError, OSError, RuntimeError):
            continue
        for test in found:
            expected, identifier = candidates[test]
            if digest == expected:
                result[link_key("case", path, test)] = terminal_link(identifier)
    return result


def terminal(log, test):
    return terminals().get(link_key("case", log, test))


if __name__ == "__main__":
    print(json.dumps(terminals()))
