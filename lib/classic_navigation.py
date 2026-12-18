"""Private link lookup for the remaining Classic forms. No HTTP file selection."""

from functools import lru_cache
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cti.classic_navigation import link_key
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links
from cti.classic_failures import load_links
from cti.classic_schedules import read_log
from tools.cti_session.dashboard import link as terminal_link


@lru_cache(maxsize=1)
def index(filename):
    # Only optional display links may fall back to the site readers.
    try:
        return navigation_links(filename)
    except NavigationUnavailable:
        return {}


def destination(role, path, test=""):
    filename = os.getenv("OPENCTI_NAVIGATION_FILE")
    return index(filename).get(link_key(role, path, test)) if filename else None


def verified_cases(path, candidates):
    """Check only catalogued failures using the dashboard's streaming reader."""
    observed = read_log(path, identify=True, candidates=candidates)
    return observed.digest, {test for test in observed.failures or {} if "\0" not in test}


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
        digest, found = verified_cases(path, candidates)
        for test in found:
            expected, identifier = candidates[test]
            if digest == expected:
                result[link_key("case", path, test)] = terminal_link(identifier)
    return result


def terminal(log, test):
    return terminals().get(link_key("case", log, test))


if __name__ == "__main__":
    print(json.dumps(terminals()))
