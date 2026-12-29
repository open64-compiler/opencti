"""Classic summary, case, rerun and remaster entry points at their original URLs."""
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode

from cti.classic_details import log_header
from cti.classic_navigation import action_file_key, link_key
from lib.classic_failure_cgi import form
from lib.classic_navigation import terminal
from lib.cti_artifact_cgi import read_artifact_bytes, roots_from_env
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links


@dataclass(frozen=True)
class Summary:
    path: Path
    info: os.stat_result
    roots: list
    text: str
    header: dict
    cases: dict
    revision: str


def load_log(path):
    roots = roots_from_env()
    if not roots:
        raise PermissionError("Configure CTI_LEGACY_ARTIFACT_ROOTS for this deployment.")
    if not path or "\0" in path:
        raise ValueError("Provide a log file.")
    name = Path(path)
    try:
        raw, info = read_artifact_bytes(name, roots)
    except FileNotFoundError:
        # Old report links have literal '+' characters. An explicitly encoded
        # path with spaces takes precedence over its pre-encoding spelling.
        if " " not in path:
            raise
        name = Path(path.replace(" ", "+"))
        raw, info = read_artifact_bytes(name, roots)
    text = raw.decode("utf-8", errors="replace")
    header = log_header(text)
    cases = {}
    remaining = 0
    for line in text.splitlines():
        if section := re.fullmatch(r"# Total Number of (.+?) =\s*(\d+)\s*", line):
            group, count = section.groups()
            remaining = int(count)
        elif remaining and line.strip() and not line.lstrip().startswith("#"):
            # Both Classic action forms also offer rows from the PASSES section.
            cases[line.strip()] = group
            remaining -= 1
    return Summary(name, info, roots, text, header, cases, sha256(raw).hexdigest())


def page(title, body):
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{escape(title)}</title>'
            f'<link rel="stylesheet" href="../css/homepages-v5.css"></head>'
            f'<body>{body}</body></html>')


def dispatch(root, action):
    from lib import classic_action_forms, classic_case_page, classic_log_page, classic_triage_actions

    method = os.environ.get("REQUEST_METHOD", "GET")
    fields = form(method)
    # Old CGI forms emitted a repeated .cgifields control for each checkbox.
    fields.pop(".cgifields", None)
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError("Duplicate form field.")
    params = {key: values[0] for key, values in fields.items()}
    path = params.get("log", "")
    if method == "GET" and action == "remaster" and not path:
        return [], page("re-master tests", classic_action_forms.render(None, action, params))
    log = load_log(path)
    # A case page can submit a remaster without visiting the bulk form.
    # Check the current routing on every write, including old open tabs.
    if (action in ("rerun", "remaster") or (action == "case" and method == "POST")) and (
            filename := os.getenv("OPENCTI_NAVIGATION_FILE")):
        role = "remaster" if action == "case" else action
        links = navigation_links(filename)
        review = links.get(link_key(role, log.path)) or links.get(
            link_key(role + "-file", action_file_key(log.info, log.revision)))
        if review:
            if ((method == "GET" and set(params) == {"log"})
                    or (action == "remaster" and params.get("submit") == "Get log file"
                        and set(params) == {"log", "submit"})):
                return ["Status: 303 See Other", "Location: " + review], ""
            return ["Status: 409 Conflict"], page(
                "Review required", 'No change was made. <a href="' + escape(review) + '">Open the native review</a>.')
    if method == "POST":
        if action == "remaster" and params.get("submit") == "Get log file":
            url = "remaster-test.cgi?" + urlencode({"log": log.path})
            return ["Status: 303 See Other", "Location: " + url], ""
        return classic_triage_actions.submit(root, action, log, params)
    if action == "log":
        return [], page("show log files", classic_log_page.render(log, params))
    if action == "case":
        test = params.get("arg", "")
        if test not in log.cases:
            params["arg"] = test.replace(" ", "+")
        title, body = "show files", classic_case_page.render(log, params)
        if target := terminal(log.path, params["arg"]):
            body = f'<p><a href="{target}">Open preserved failure in Terminal</a></p>' + body
    else:
        title, body = "CTI " + action, classic_action_forms.render(log, action, params)
    return [], page(title, body)


def main(root, action):
    try:
        headers, body = dispatch(root, action)
    except NavigationUnavailable:
        headers = ["Status: 503 Service Unavailable"]
        body = page("Unavailable", "Check the private action routing. No change was made.")
    except (PermissionError, FileNotFoundError, IsADirectoryError):
        headers = ["Status: 403 Forbidden"]
        body = page("Unavailable", "Check the approved artifact roots, campaign and operator permissions.")
    except (KeyError, ValueError, OverflowError) as exc:
        headers = ["Status: 400 Bad Request"]
        body = page("Invalid Classic request", escape(str(exc) or "Invalid or oversized request."))
    except (OSError, subprocess.SubprocessError, RuntimeError):
        headers = ["Status: 502 Bad Gateway"]
        body = page("Classic service unavailable", "Check the artifacts and site service before retrying.")
    headers += ["Content-Type: text/html; charset=utf-8", "Cache-Control: no-store",
                "X-Content-Type-Options: nosniff", "X-Frame-Options: SAMEORIGIN"]
    sys.stdout.buffer.write(("\r\n".join(headers) + "\r\n\r\n" + body).encode("utf-8"))
