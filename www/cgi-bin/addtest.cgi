#!/usr/bin/env python3
"""Classic add-test form CGI implemented in Python."""
from __future__ import annotations

from html import escape
import os
from pathlib import Path
import shlex
import sys
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lib.classic_data import classic_environment, read_schedule, schedule_payload
from lib.classic_failure_cgi import form as cgi_form
from lib.classic_navigation import destination

NONE = "None"
DOIT = "Do it!"
PREVIEW = "Preview it!"
SHOW_TMCONFIG = "show all test customizable variables"
SHOW_ALL = "show all the environment variables"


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
    values = {"email_id_ck": "", "cti_groups_ck": ""}
    from http.cookies import SimpleCookie
    cookie = SimpleCookie()
    try:
        cookie.load(os.environ.get("HTTP_COOKIE", ""))
        for key in values:
            if key in cookie:
                values[key] = cookie[key].value
    except Exception:
        pass
    return values


def option_list(root, env):
    candidates = [Path(env.get("CTI_HOME", root)) / "conf/TestLevelCustomizableOptions.conf",
                  root / "conf/TestLevelCustomizableOptions.conf"]
    options = {}
    for path in candidates:
        try:
            for raw in path.read_text(encoding="latin-1").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                name, _, comment = line.partition("@")
                name = name.strip()
                if name:
                    options[name] = comment.strip()
            break
        except OSError:
            continue
    return options


def help_text(env):
    return f"""Classic Add new CTI test
Usage: addtest.cgi
  target       Target path, as in ${{CTI_GROUPS}}/{{Target}}
  CTI_GROUPS   The CTI groups root directory
  file_sources One or more source file names separated by spaces
  user_id      Your user ID
  comments     Comments describing the test
  tmconfig     Optional tmconfig file
  golden_files Master error file names
  masters      Master output file names
  preview      Preview the enrollment without applying changes
  customize=1  List customizable options
  help=1       Show this help message"""


def customize_page():
    rows = [
        ("customize=1", "to get the list of customizable options (this page)"),
        ("vars={n}", "to specify n additional environment variables to be rendered"),
        ("help=1", "to display the TM add help message"),
        ("mail={e-mail_address}", "to specify a default value for e-mail address"),
        ("target={target_path}", "to specify a default value for target"),
        ("show_tmconfig=1", "to display all the existent test level customizable options"),
        ("show_all_vars=1", "to display, along with the existent test level customizable options, all other environment variables"),
        ("width={n}", "to specify the form width, default is 60"),
        ("option=value", "to specify a default value for a test level customizable option"),
        ("cct=1", "to display the cycle count test radio buttons"),
    ]
    body = "".join(f"<tr><td><b>{escape(key)}</b></td><td>&nbsp; - {escape(text)}</td></tr>" for key, text in rows)
    return html_page("Customize add new CTI test page", f"<h3>List of customizable options</h3><table>{body}</table>")


def get_form(root, params, env):
    if params.get("customize"):
        return customize_page()
    if params.get("help"):
        return html_page("Add new CTI test", f"<pre><code>{escape(help_text(env))}</code></pre>")
    width = params.get("width", "60")
    try:
        width_int = int(width)
        if width_int < 20 or width_int > 200:
            width_int = 60
    except ValueError:
        width_int = 60
    options = option_list(root, env)
    cookie_values = cookies()
    email = params.get("mail") or cookie_values["email_id_ck"]
    groups = params.get("CTI_GROUPS") or cookie_values["cti_groups_ck"]
    target = params.get("target", "")
    vars_count = params.get("vars", "3")
    try:
        vars_count = str(max(0, min(30, int(vars_count))))
    except ValueError:
        vars_count = "3"
    options_html = "".join(
        f'<option value="{escape(name)}" title="{escape(comment)}">{escape(name)}</option>'
        for name, comment in sorted(options.items()))
    rows = []
    pre = 0
    for key, value in params.items():
        if key in options:
            pre += 1
            value = value.replace(" ", "+") if "DATA_MODE" in key else value
            rows.append(f"<tr><td><select name=\"opt_name_{pre}\"><option value=\"{escape(key)}\">{escape(key)}</option>"
                        f"</select></td><td>= <input type=\"text\" name=\"opt_value_{pre}\" value=\"{escape(value)}\" size=\"40\" maxlength=\"200\"></td></tr>")
    try:
        total = int(vars_count)
    except ValueError:
        total = 3
    for index in range(pre + 1, pre + total + 1):
        rows.append(f"<tr><td><select name=\"opt_name_{index}\"><option value=\"{NONE}\">{NONE}</option>{options_html}</select></td>"
                    f"<td>= <input type=\"text\" name=\"opt_value_{index}\" value=\"\" size=\"40\" maxlength=\"200\"></td></tr>")
    add_vars = ('<p>Additional env vars: ' +
                " ".join(f'<a href="./addtest.cgi?{urlencode({"vars": n})}">{n}</a>' for n in range(1, 4)) +
                '</p>')
    registry = destination("registry", "options")
    registry_html = (f'<p><a href="{escape(registry)}">Options reference</a></p>' if registry
                     else '<p><a href="./describe-cti-options.cgi">Options reference</a></p>')
    enroll = destination("enroll", "git")
    enroll_html = f'<p><a href="{escape(enroll)}">Add tests to the Git suite</a></p>' if enroll else ""
    tmconfig_html = ""
    if params.get("show_tmconfig") or params.get("show_all_vars"):
        tmconfig_html = "<pre><code>" + escape("\n".join(f"{key} = " for key in sorted(options))) + "</code></pre>"
    form = f"""{enroll_html}<p><a href="./addtest.cgi?customize=1">Customizable options</a></p>
<form method="post" enctype="multipart/form-data" action="./addtest.cgi" name="add_test">
<h1>Add a new CTI test</h1>
<table>
<tr><td>list of files:</td><td><textarea name="file_sources" rows="5" cols="{int(width_int * 5 / 6)}"></textarea></td></tr>
<tr><td>Configuration file (default tmconfig)</td><td>{tmconfig_html}<input type="text" name="tmconfig" size="{width_int}" maxlength="80"></td></tr>
<tr><td>CTI_GROUPS<br>(ex:/wsp/bexguru/T_CTI_GROUPS_Tree_TOT)</td><td><input type="text" name="CTI_GROUPS" value="{escape(groups)}" size="{width_int}" maxlength="80"></td></tr>
<tr><td>Target path, as in ${{CTI_GROUPS}}/{{Target}}</td><td><input type="text" name="target" value="{escape(target)}" size="{width_int}" maxlength="80">
<input type="submit" name="post_tmconfig" value="{SHOW_TMCONFIG}"> <input type="submit" name="post_all_vars" value="{SHOW_ALL}"></td></tr>
<tr><td><input type="hidden" name="vars" value="{vars_count}">{add_vars}</td><td><table>{''.join(rows)}</table></td></tr>
<tr><td>Master error (only regression)</td><td><textarea name="golden_files" rows="2" cols="{width_int}"></textarea></td></tr>
<tr><td>Master output (only regression)</td><td><textarea name="masters" rows="2" cols="{width_int}"></textarea></td></tr>
<tr><td>Comments</td><td><input type="text" name="comments" size="{width_int}" maxlength="80"></td></tr>
<tr><td>Your email address</td><td><input type="text" name="email_id" value="{escape(email)}" size="20" maxlength="80"></td></tr>
<tr><td>YOUR USERID</td><td><input type="text" name="user_id" value="{escape(params.get('user_id', ''))}" size="20" maxlength="80"></td></tr>
</table>
<p><input type="submit" name="doit" value="{DOIT}"> <input type="submit" name="preview" value="{PREVIEW}"></p>
</form>
{registry_html}
<p>For more info check the <a href="./addtest.cgi?help=1">TM add help</a> message.</p>"""
    return html_page("Add new CTI test", form)


def post_form(root, fields, env):
    params = {key: values[-1] for key, values in fields.items()}
    if params.get("post_tmconfig") or params.get("post_all_vars"):
        return ("redirect", {key: value for key, value in params.items()
                             if key not in ("post_tmconfig", "post_all_vars")})
    errors = []
    if not params.get("CTI_GROUPS"):
        errors.append("Please specify the CTI_GROUPS path ?!")
    if not params.get("target"):
        errors.append("Where do I go (Target directory) ?!")
    if not params.get("file_sources"):
        errors.append("Got a name for me (Test name) ?!")
    if not params.get("user_id"):
        errors.append("Please specify the YOUR_ID ?!")
    if errors:
        return ("error", errors)
    # Build a transparent command preview. The classic external addtest helper
    # is intentionally not invoked directly; use the Git enrollment route for
    # repository writes when it is configured.
    options = {}
    for key, value in params.items():
        if key.startswith("opt_name_"):
            suffix = key[len("opt_name_"):]
            name = value
            opt_value = params.get("opt_value_" + suffix, "")
            if name and name != NONE:
                if not opt_value:
                    return ("error", [f"Fill in a value for the {name} aditional option !"])
                options[name.split("___", 1)[0]] = opt_value
    name = params.get("file_sources", "").split()[0] if params.get("file_sources", "").split() else ""
    name = Path(name).name.split(".", 1)[0]
    if not name:
        return ("error", ["Got a name for me (Test name) ?!"])
    command = ["addtest", "-CTI_GROUPS", params["CTI_GROUPS"], "-w", params["target"],
               "-user", params["user_id"], "-v"]
    if params.get("comments"):
        command += ["-r", params["comments"].replace(" ", ".")]
    if params.get("email_id"):
        command += ["-m", params["email_id"]]
    if params.get("preview"):
        command.append("-dryrun")
    if params.get("tmconfig"):
        command += ["-cf", params["tmconfig"]]
    for item in params.get("file_sources", "").split():
        command += ["-f", item]
    for item in params.get("golden_files", "").split():
        command += ["-me", item]
    for item in params.get("masters", "").split():
        command += ["-mo", item]
    for key, value in sorted(options.items()):
        command += ["-cv", f'{key}="{value}"']
    command.append(name)
    enroll = destination("enroll", "git")
    body = f"<pre><code>{escape(shlex.join(command))}</code></pre>"
    if enroll:
        body += (f'<p>Use the <a href="{escape(enroll)}">Git test enrollment</a> workflow to apply '
                 "this change into the configured suite.</p>")
    else:
        body += "<p>Classic add-test preview only. Configure Git enrollment to apply changes.</p>"
    body += '<p><a href="./addtest.cgi">Back to Add a new CTI test</a></p>'
    return ("html", body)


def main():
    env = classic_environment(ROOT)
    env.update({key: value for key, value in os.environ.items() if value != ""})
    method = os.environ.get("REQUEST_METHOD", "GET")
    try:
        if method == "GET":
            from urllib.parse import parse_qs
            parsed = parse_qs(os.environ.get("QUERY_STRING", ""), keep_blank_values=True)
            params = {key: values[-1] for key, values in parsed.items()}
            output = headers() + get_form(ROOT, params, env)
        elif method == "POST":
            fields = cgi_form("POST")
            kind, data = post_form(ROOT, fields, env)
            if kind == "redirect":
                location = "./addtest.cgi?" + urlencode({**data, "show_tmconfig": 1})
                output = f"Status: 302 Found\r\nLocation: {location}\r\nCache-Control: no-store\r\n\r\n"
            elif kind == "error":
                body = "".join(f"<pre><font color=\"red\">Error: {escape(item)}</font></pre>" for item in data)
                output = headers("400 Bad Request") + html_page("Add new CTI test", body)
            else:
                base_headers = headers()
                extra = []
                email = {key: values[-1] for key, values in fields.items()}.get("email_id", "")
                if email:
                    extra.append(f"Set-Cookie: email_id_ck={quote(str(email), safe='')}; "
                                 "Max-Age=7776000; Path=/")
                output = (base_headers.rstrip("\r\n") +
                          ("\r\n" + "\r\n".join(extra) if extra else "") +
                          "\r\n\r\n" + html_page("Add new CTI test", data))
        else:
            output = headers("405 Method Not Allowed") + html_page(
                "Add new CTI test", "<pre>Error: Expected GET or POST.</pre>")
    except Exception as exc:
        output = headers("400 Bad Request") + html_page(
            "Add new CTI test", f"<pre>Error: {escape(str(exc))}</pre>")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
