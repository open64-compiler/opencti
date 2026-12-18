"""Private link lookup for the remaining Classic forms. No HTTP file selection."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cti.classic_navigation import SCHEMA, link_key
from cti.classic_failures import load_links
from cti.classic_schedules import read_log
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


@lru_cache(maxsize=1)
def terminals():
    """One request, one private catalog and one identity check per distinct log."""
    catalog = os.getenv("CTI_SESSION_LINKS_FILE")
    origin = os.getenv("OPENCTI_LINK_ORIGIN")
    if not catalog or not origin or not origin.startswith(("https://", "http://")):
        return {}
    try:
        bindings = load_links(Path(catalog), origin)
        checked, result = {}, {}
        for (path, test), (digest, identifier) in bindings.items():
            if path not in checked:
                checked[path] = read_log(path, identify=True)
            live = checked[path]
            if live.digest == digest and test in (live.failures or {}):
                result[link_key("case", path, test)] = terminal_link(identifier)
        return result
    except (ValueError, OSError, TypeError):
        return {}


def terminal(log, test):
    return terminals().get(link_key("case", log, test))


if __name__ == "__main__":
    print(json.dumps(terminals()))
