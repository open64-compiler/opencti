#!/usr/bin/env python3
"""Classic dTM web command gateway implemented in Python."""
from __future__ import annotations

from html import escape
from http.cookies import SimpleCookie
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, quote, urlencode

# Reject old bookmarks and saved forms before interpreting a command, even when
# the pilot URL is empty or malformed.
if "OPENCTI_DTM_PILOT_URL" in os.environ:
    sys.stdout.buffer.write(
        b"Status: 410 Gone\r\nCache-Control: no-store\r\n"
        b"Content-Type: text/plain; charset=UTF-8\r\n\r\n"
        b"Classic dTM controls are disabled. Review the ticket in the dTM pilot dashboard.\n")
    sys.exit(0)


def read_fields():
    method = os.environ.get("REQUEST_METHOD", "GET")
    fields = {}
    query = os.environ.get("QUERY_STRING", "").replace(";", "&")
    for key, values in parse_qs(query, keep_blank_values=True, errors="strict", max_num_fields=200).items():
        fields[key] = values[-1]
    if method == "POST":
        length = int(os.environ.get("CONTENT_LENGTH") or 0)
        if length < 0 or length > 8 * 1024 * 1024:
            raise ValueError("Invalid form length.")
        raw = sys.stdin.buffer.read(length)
        if len(raw) != length:
            raise ValueError("Incomplete form.")
        kind = os.environ.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
        if kind == "application/x-www-form-urlencoded":
            for key, values in parse_qs(raw.decode("ascii"), keep_blank_values=True, errors="strict",
                                        max_num_fields=200).items():
                fields[key] = values[-1]
        else:
            raise ValueError("Expected a Classic form.")
    return method, fields


def cookie_values():
    values = {}
    cookie = SimpleCookie()
    try:
        cookie.load(os.environ.get("HTTP_COOKIE", ""))
        for key in ("name_ck", "info_ck"):
            if key in cookie:
                values[key] = cookie[key].value
    except Exception:
        pass
    return values


def simple_headers(status="200 OK", extra=()):
    lines = [f"Content-Type: text/html; charset=utf-8", "Cache-Control: no-store",
             "X-Content-Type-Options: nosniff"]
    prefix = ""
    if status.startswith("302") or status.startswith("303"):
        prefix = f"Status: {status}\r\n"
    else:
        prefix = f"Status: {status}\r\n"
    lines.extend(extra)
    return (prefix + "\r\n".join(lines) + "\r\n\r\n")


def redirect(location, cookies=()):
    lines = [f"Status: 302 Found", f"Location: {location}", "Cache-Control: no-store"]
    for name, value in cookies:
        lines.append(f"Set-Cookie: {name}={quote(str(value), safe='')}; Max-Age=7776000; Path=/")
    return ("\r\n".join(lines) + "\r\n\r\n")


def html_page(title, body):
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{escape(title)}</title>"
            "<link rel=\"stylesheet\" href=\"../css/homepages-v5.css\"></head>"
            f"<body>{body}</body></html>")


def dtmhost(dtmhome, params):
    if params.get("server"):
        return params["server"]
    config = Path(dtmhome) / "conf/dTM_conf.xml"
    text = config.read_text(encoding="latin-1")
    match = re.search(r"<host>\s*(.+?)\s*</host>", text)
    if not match:
        raise ValueError(f"dTM host not found in file {config}")
    return match.group(1)


def run_tool(dtmhome, args):
    tool = Path(dtmhome) / "bin/dtm"
    if not tool.is_file():
        raise ValueError(f"dTM command not found: {tool}")
    argv = [str(tool), *args]
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=120)
        return result.stdout or ""
    except PermissionError:
        # Support a non-executable Python script in test deployments.
        result = subprocess.run([sys.executable, str(tool), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=120)
        return result.stdout or ""
    except subprocess.TimeoutExpired:
        return ""


def get_form(params):
    dtmhome = params.get("dtmhome")
    if not dtmhome:
        raise ValueError("dtmhome is not specified")
    phps = "./" + params["phps"] if params.get("phps") else "./dTMState.php"
    if not params.get("server") and not params.get("dtmhome"):
        raise ValueError("dtmhome is not specified")
    host = dtmhost(dtmhome, params)
    server_suffix = "&server=" + quote(str(host), safe="") if host else ""

    if params.get("switch") and params.get("host"):
        mach = params["host"]
        mode = params["switch"]
        if mode == "enable":
            run_tool(dtmhome, ["-enable", mach, "-server", host])
            return redirect(f"{phps}?dumpPool=null&server={quote(str(host), safe='')}")
        if mode == "disable":
            cookies = cookie_values()
            name = cookies.get("name_ck", "")
            info = cookies.get("info_ck", "")
            body = f"""<h1> Preparation to Disable Machine {escape(mach)} </h1>
<pre>
<form method="POST">
<input type="hidden" name="mach" value="{escape(mach)}">
<input type="hidden" name="dtmhost" value="{escape(str(host))}">
<input type="hidden" name="dtmhome" value="{escape(str(dtmhome))}">
<input type="hidden" name="phps" value="{escape(phps)}">
<h3>Please input your name and a few word as to <br>
why you disable the nachine</h3>
Your Name  <input type="text" name="person" value="{escape(name)}" size=40>
The Reason <input type="text" name="info" value="{escape(info)}" size=40>

<input type="submit" NAME="submit" VALUE="Start to disable it">
</form>
</pre>"""
            return simple_headers("200 OK") + html_page("Add new CTI test", body)

    if params.get("user") and params.get("cancel"):
        args = []
        if params.get("bgserver"):
            args.append("-bg")
        args += ["-cancel", params["cancel"]]
        run_tool(dtmhome, args)
        if params.get("dumpPool"):
            newpage = f"{phps}?dumpPool={quote(str(params['dumpPool']), safe='')}"
        elif params.get("dumpUser"):
            newpage = f"{phps}?dumpUser={quote(str(params['dumpUser']), safe='')}"
        else:
            newpage = phps
        if params.get("arch"):
            newpage += "&arch=" + quote(str(params["arch"]), safe="")
        newpage += server_suffix
        return redirect(newpage)

    # No recognized action: return an empty successful response like the old CGI.
    return simple_headers("200 OK") + html_page("dTM command", "")


def post_form(params):
    dtmhome = params.get("dtmhome")
    if not dtmhome:
        raise ValueError("dtmhome is not specified")
    mach = params.get("mach", "")
    host = params.get("dtmhost") or dtmhost(dtmhome, params)
    person = params.get("person", "")
    info = params.get("info", "")
    phps = "./" + params["phps"] if params.get("phps") else "./dTMState.php"
    args = ["-disable", mach, f"-user={person}", f"-info={info}"]
    run_tool(dtmhome, args)
    url = f"{phps}?dumpPool=null&server={quote(str(host), safe='')}"
    cookies = [("name_ck", person), ("info_ck", info)]
    return redirect(url, cookies)


def main():
    try:
        method, params = read_fields()
        if method == "GET":
            output = get_form(params)
        elif method == "POST":
            output = post_form(params)
        else:
            output = simple_headers("405 Method Not Allowed") + html_page(
                "dTM command", "<pre>Error: Method not allowed</pre>")
    except Exception as exc:
        output = simple_headers("400 Bad Request") + html_page(
            "dTM command", f"<pre><font color=\"red\">Error: {escape(str(exc))}</font></pre>")
    sys.stdout.buffer.write(output.encode("utf-8"))


if __name__ == "__main__":
    main()
