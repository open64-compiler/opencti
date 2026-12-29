#!/usr/bin/env python3
"""Classic start-tests form CGI implemented in Python."""
from __future__ import annotations

from html import escape
from http.cookies import SimpleCookie
import os
from pathlib import Path
import shlex
import subprocess
import sys
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lib.classic_data import classic_environment, read_schedule, schedule_payload
from lib.classic_failure_cgi import form as cgi_form
from lib.cti_dashboard_metadata import NavigationUnavailable, navigation_links, links_digest
from cti.classic_navigation import link_key

ALL = "The whole list"
DOIT = "Do it!"
PREVIEW = "Preview it!"
ACTIONS = {"run": "run", "validate schedule": "validate", "validate": "validate",
           "dryrun": "dryrun"}


def headers(status=""):
    prefix = f"Status: {status}\r\n" if status else ""
    return (prefix + "Content-Type: text/html; charset=utf-8\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n\r\n")


def html_page(title, body):
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{escape(title)}</title>"
            "<link rel=\"stylesheet\" href=\"../css/homepages-v5.css\"></head>"
            f"<body>{body}</body></html>")


def cookies():
    values = {"email_id_ck": "", "work_view_ck": "", "user_id_ck": ""}
    cookie = SimpleCookie()
    try:
        cookie.load(os.environ.get("HTTP_COOKIE", ""))
        for key in values:
            if key in cookie:
                values[key] = cookie[key].value
    except Exception:
        pass
    return values


def dtm_server(root):
    configured = os.environ.get("DTM_SERVER", "")
    if configured:
        return configured
    home = Path(os.environ.get("DTM_HOME") or root / "dtm")
    config = home / "conf/dTM_conf.xml"
    try:
        text = config.read_text(encoding="latin-1")
        import re
        match = re.search(r"<host>\s*(.+?)\s*</host>", text)
        if match:
            return match.group(1)
    except OSError:
        pass
    return "localhost"


def schedule_rows(root, sched, env):
    path = Path(sched)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Specify an absolute schedule file.")
    schedule = read_schedule(path, env)
    tests = []
    machines = []
    for row in schedule.rows:
        opt = Path(str(row.get("OPTIONS") or "")).name
        view = str(row.get("VIEW") or "")
        tests.append(f"{opt},{view}")
        machine = str(row.get("MACHINE") or "").strip()
        if machine and machine not in machines:
            machines.append(machine)
    return schedule, tests, machines


def tool_help(env):
    tool = env.get("Tm_schedule") or str(ROOT / "bin/tm-schedule.py")
    path = Path(tool)
    if not path.exists():
        return f"{tool} -help\n\nSchedule launcher is not installed."
    try:
        result = subprocess.run([sys.executable, str(path), "-help"],
                                capture_output=True, text=True, timeout=15)
        return result.stdout or result.stderr or ""
    except Exception as exc:
        return f"{tool} -help\n\n{exc}"


def get_form(root, params, env):
    sched = params.get("sched", "")
    if not sched:
        raise ValueError("No schedule file was specified.")
    schedule, tests, machines = schedule_rows(root, sched, env)
    if params.get("help"):
        help_text = tool_help(env)
        return html_page("Start CTI tests",
                         f"<pre><code>{escape(Path(env.get('Tm_schedule') or ROOT / 'bin/tm-schedule.py').name)} -help\n\n"
                         f"{escape(help_text)}</code></pre>")
    cookie_values = cookies()
    email = cookie_values["email_id_ck"]
    user = cookie_values["user_id_ck"] or env.get("CTI_user", env.get("USER", ""))
    work_view = cookie_values["work_view_ck"] or env.get("CTI_view", "")
    machine_default = " ".join(machines)
    options = "".join(f'<option value="{escape(str(item))}">{escape(str(item))}</option>'
                      for item in ("run", "validate schedule"))
    test_options = "".join(
        f'<option value="{escape(test)}"{" selected" if test == ALL else ""}>{escape(test)}</option>'
        for test in [ALL, *tests])
    machines_html = "".join(f'<option value="{escape(m)}">{escape(m)}</option>'
                            for m in sorted(set(machines)))
    form = f"""<form method="post" enctype="multipart/form-data" name="start_test">
<input type="hidden" name="sched" value="{escape(sched)}">
<h1>Start CTI tests</h1>
<table><tr><td>Schedule file:</td><td>{escape(sched)}</td></tr>
<tr><td>Option_file,view_name :</td><td><select multiple name="tests" size="{min(max(len(tests) + 2, 2), 35)}">{test_options}</select></td></tr>
<tr><td>Do:</td><td><select name="action">{options}</select></td></tr>
<tr><td>Work view:</td><td><input type="text" name="work_view" value="{escape(work_view)}" size="40"></td></tr>
<tr><td>User:</td><td><input type="text" name="user_id" value="{escape(user)}" size="40"></td></tr>
<tr><td>Your email address:</td><td><input type="text" name="email_id" value="{escape(email)}" size="40"></td></tr>
<tr><td>Launch machine:</td><td><input type="text" name="launch_machine" value="{escape(machine_default)}" size="40"></td></tr>
</table>
<p><input type="submit" name="doit" value="{DOIT}"> <input type="submit" name="preview" value="{PREVIEW}"></p>
</form>
<p>For more info check the <a href="./start_tests.cgi?{urlencode({'sched': sched, 'help': 1})}">tm-schedule help</a> message.</p>"""
    return html_page("Start CTI tests", form)


def post_form(root, fields, env):
    if any(len(values) != 1 for key, values in fields.items() if key != "tests"):
        raise ValueError("Duplicate form field.")
    params = {key: values[0] for key, values in fields.items() if key != "tests"}
    tests = fields.get("tests", [])
    # A repeated select is one field with several values in CGI.pm.
    if len(tests) == 1 and " " in tests[0] and not tests[0].startswith("The whole"):
        tests = tests[0].split()
    if not tests or all(not item for item in tests):
        return None, None, "Select some tests [Tests/Option files = ?!]"
    user = params.get("user_id", "")
    if not user:
        return None, None, "Select some tests [User = ?!]"
    sched = params.get("sched", "")
    if not sched:
        raise ValueError("No schedule file was specified.")
    launch_machine = params.get("launch_machine") or dtm_server(root)
    tool = env.get("Tm_schedule") or str(ROOT / "bin/tm-schedule.py")
    command = [tool]
    if sched:
        command += ["-s", sched]
    if params.get("work_view"):
        command += ["-v", params["work_view"]]
    action = params.get("action", "run")
    action_key = ACTIONS.get(action)
    if action_key == "run":
        command.append("-run")
    elif action_key == "validate":
        command.append("-validate")
    if params.get("email_id"):
        command += ["-m", params["email_id"]]
    if params.get("preview"):
        command.append("-dryrun")
    for test in tests:
        if test and test != ALL:
            command.append(test)
    command += ["-no_match", "-ignore_days"]
    remote = shlex.join(command)
    shell = env.get("Secure_Shell") or env.get("CTI_SHELL") or "ssh"
    argv = [shell, launch_machine, "-l", user, remote]
    display = shlex.join(argv)
    output = ""
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=15, env=env)
        output = result.stdout or ""
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
    except OSError as exc:
        output = f"Unable to launch the schedule command: {exc}"
    body = (f"<pre>{escape(display)}\n{escape(output)}</pre>")
    if action_key == "run":
        dtm_web = env.get("DTM_WEBHOME", "")
        link = (f"{dtm_web.rstrip('/')}/cgi-bin/dTMState.php" if dtm_web
                else "./dTMState.php")
        body += f'<p>You can check the on-going tests at <a href="{escape(link)}"> dTM status </a></p>'
    cookie_headers = []
    for name, key in (("email_id_ck", "email_id"), ("work_view_ck", "work_view"), ("user_id_ck", "user_id")):
        value = params.get(key, "")
        if value:
            cookie_headers.append({"name": name, "value": value})
    return html_page("Start CTI tests", body), cookie_headers, None


def main():
    env = classic_environment(ROOT)
    # CGI scripts use the request environment plus configured site values.
    env.update({key: value for key, value in os.environ.items() if value != ""})
    method = os.environ.get("REQUEST_METHOD", "GET")
    try:
        if method == "GET":
            query = os.environ.get("QUERY_STRING", "")
            from urllib.parse import parse_qs
            parsed = parse_qs(query, keep_blank_values=True)
            params = {key: values[-1] for key, values in parsed.items()}
            output = headers() + get_form(ROOT, params, env)
        elif method == "POST":
            fields = cgi_form("POST")
            html, cookie_headers, error = post_form(ROOT, fields, env)
            if error:
                output = headers("400 Bad Request") + html_page(
                    "Start CTI tests", f"<pre>Error: {escape(error)}</pre>")
            else:
                base_headers = headers()
                cookie_lines = []
                for item in cookie_headers or []:
                    cookie_lines.append(f"Set-Cookie: {item['name']}={quote(str(item['value']), safe='')}; "
                                        "Max-Age=7776000; Path=/")
                output = (base_headers.rstrip("\r\n") + ("\r\n" + "\r\n".join(cookie_lines) if cookie_lines else "")
                          + "\r\n\r\n" + html)
        else:
            output = headers("405 Method Not Allowed") + html_page(
                "Start CTI tests", "<pre>Error: Expected GET or POST.</pre>")
    except Exception as exc:
        output = headers("400 Bad Request") + html_page(
            "Start CTI tests", f"<pre>Error: {escape(str(exc))}</pre>")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
