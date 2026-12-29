"""Build Classic rerun and remaster requests. Only a site-approved log may launch."""
from email.message import EmailMessage
from html import escape
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
from urllib.parse import quote, urlencode

from cti.classic_links import producer_urls
from cti.classic_details import child_parts, within
from lib.classic_case_page import case_layout
from lib.classic_data import classic_environment
from lib.classic_triage import page
from lib.cti_dashboard_metadata import failure_codes

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
FILE = re.compile(r"[A-Za-z0-9_./+-]+")
PREVIEW = "Preview it !"
# Classic TM.py applies -x *after* -w, -l, -m and the options file, just before
# resetting the workspace. Never let the old attempt override the new one.
SESSION_KEYS = {
    "TEST_WORK_DIR", "LOG", "SEND_LOG", "DISTRIBUTED_TM", "DTM_POOL", "CTI_GROUPS",
    "CURRENT_VIEW", "WRKROOT", "SELECTIONS", "SKIP_SELECTIONS", "TESTS",
}


def approved(log, action):
    """Keep site authority out of the query, cookies, hidden fields and saved work."""
    path = os.environ.get("CTI_CLASSIC_ACTIONS")
    actor = os.environ.get("REMOTE_USER")
    origin = os.environ.get("HTTP_ORIGIN")
    if not path or not actor or not origin or not NAME.fullmatch(actor):
        raise PermissionError
    site = json.loads(Path(path).read_text(encoding="utf-8"))
    rule = site["logs"].get(str(log.path), {})
    users = rule.get(action, [])
    if (site["origin"] != origin or origin == "null" or rule.get("sha256") != log.revision
            or not isinstance(users, list) or actor not in users):
        raise PermissionError
    return rule


def selected(log, params, env):
    codes = failure_codes(Path(env["CTI_HOME"]) / "conf/TestResultTypes.conf")
    tests = []
    for key in params:
        if key.startswith("ck_"):
            code, _, test = key[3:].partition("_")
            if test not in log.cases or code != (codes.get(log.cases[test]) or "UNK"):
                raise ValueError("Select tests from the current summary.")
            tests.append(test)
    if not tests:
        raise ValueError("Select at least one test.")
    return tests


def rerun_options(header, tests):
    selections, units, variables = [], {}, set()
    lines = []
    for option in (header["OPTIONS_FILE"], header.get("OPTIONSFILE2")):
        if option and option != "no_options_file":
            lines.append(". " + shlex.quote(option))
    if not lines:
        raise ValueError("No saved options file.")
    for test in tests:
        unit, _, name = test.rpartition("/")
        if "/" in unit and unit.startswith(("Regression/", "Lang/")):
            if unit not in units:
                selections.append(unit)
                units[unit] = []
            units[unit].append(name)
        else:
            selections.append(test)
    lines.append('export SELECTIONS="' + " ".join(selections) + '"')
    for unit, names in units.items():
        var = re.sub(r"[-/. ]", "_", unit) + "_TESTS"
        if not NAME.fullmatch(var) or var in variables:
            raise ValueError("Ambiguous or unsupported Classic unit name.")
        variables.add(var)
        lines.append(f'export {var}="{" ".join(names)}"')
    return "\n".join(lines) + "\n\n"


def saved_flags(log):
    # The regression driver writes one quoted NAME=value per override.
    result = []
    for line in log.text.splitlines():
        if line.startswith(("# END OF HEADER", "# http://", "# https://")):
            break
        if match := re.fullmatch(r"# (-px|-x) (.+)", line):
            for item in shlex.split(match[2]):
                name, sep, _ = item.partition("=")
                if not sep or not re.fullmatch(r"[A-Za-z_]\w*", name):
                    raise ValueError("Unsupported saved override.")
                # RUN_TESTS and LINK_TESTS are execution controls, including
                # their group/unit overrides. Only discard stale case lists.
                execution = re.search(r"(?:^|_)(?:RUN|LINK)_TESTS$", name)
                if name in SESSION_KEYS or (name.endswith("_TESTS") and not execution):
                    continue
                result.extend([match[1], item])
    return result


def worker(env, pool, arch):
    name, _, hosts = pool.partition(":")
    if hosts:
        return hosts.split(",")[0]
    client = Path(env["DTM_HOME"]) / "bin/dtm.py"
    reply = subprocess.check_output([client, "-pool_status", name], text=True, timeout=30)
    for row in reply.splitlines():
        fields = row.split(":")
        if (len(fields) == 6 and fields[0] == name and fields[2] == arch
                and fields[4:] == ["true", "true"]):
            return fields[1]
    raise ValueError("No enabled worker for this pool and architecture.")


def remote(env, host, user, command):
    if not NAME.fullmatch(host) or not NAME.fullmatch(user):
        raise ValueError("Check the configured Classic host and user.")
    # OpenSSH sends its trailing arguments as one remote shell command.
    # Quote once for that shell and never invoke a local shell.
    return subprocess.run([env["Secure_Shell"], "-l", user, host, command],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", timeout=600)


def reserve(original, options):
    # Keep rerun.*.log discoverable by the Classic and React report exporters.
    # An exclusive .opt reserves the stem. Never reuse an old log or workspace.
    for _ in range(8):
        base = original / f"rerun.{secrets.randbits(96)}"
        paths = tuple(Path(f"{base}.{suffix}") for suffix in ("opt", "work", "log", "out"))
        if any(os.path.lexists(path) for path in (*paths[1:], Path(str(paths[1]) + ".clean"))):
            continue
        try:
            fd = os.open(paths[0], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(options)
            stream.flush()
            os.fchmod(stream.fileno(), 0o640)
        return paths
    raise FileExistsError("Could not reserve an unused rerun name.")


def rerun(log, params, env, tests, rule):
    header = log.header
    original = Path(header["TEST_WORK_DIR"])
    view = params.get("run_view", header.get("VIEW", ""))
    wrkroot = params.get("run_wrkroot", header.get("WRKROOT", ""))
    default = re.split("[/#]", header.get("DTM_POOL", ""))[0]
    pool = params.get("dtm_pool") or default
    if not re.fullmatch(r"[\w.][\w.-]*(?::[\w.-]+(?:,[\w.-]+)*)?", pool):
        raise ValueError("Select a valid dTM pool.")
    options = rerun_options(header, tests)
    args = saved_flags(log)
    if header.get("DTM_CPUARCH") == "x86_64":
        args.append("-native")
    args.extend(["-x", f"DTM_POOL={pool}"])
    args.extend(["-m", params["send_log"]] if params.get("send_log") else ["-nomail"])
    args.extend(["clean", "run"])
    host = None
    if rule is None:
        opt, work, result, out = (original / ("rerun.preview." + s) for s in ("opt", "work", "log", "out"))
    else:
        for key, value, saved in (("views", view, header.get("VIEW", "")),
                                  ("wrkroots", wrkroot, header.get("WRKROOT", "")), ("pools", pool, default)):
            choices = rule.get(key, [])
            if value != saved and (not isinstance(choices, list) or value not in choices):
                raise PermissionError
        host = worker(env, pool, header.get("DTM_CPUARCH", ""))
        opt, work, result, out = reserve(original, options)
    command = ["env", "CTI_GROUPS=" + header["CTI_GROUPS"], "WRKROOT=" + wrkroot,
               env["CTI_HOME"] + "/bin/TM.py", "-d" if header.get("DISTRIBUTED_TM") == "true" else "-nod",
               "-l", str(result), "-w", str(work), "-f", str(opt), *args]
    if view and view != "None":
        command = [env["CT"], "setview", "-exec", shlex.join(command), view]
    if rule is None:
        return None, options + "\n" + shlex.join(command), ""
    launch = f"umask 027; set -C; nohup {shlex.join(command)} >{shlex.quote(str(out))} 2>&1 </dev/null &"
    response = remote(env, host, env["CTI_USER"], launch)
    note = (f"Original log: {log.path}\nOptions file: {opt}\nLog file: {result}\n"
            f"Work dir: {work}\nTM output: {out}\n")
    # The worker writes a fresh path. Only the next failure export can register
    # it with the dashboard, so keep the live, root-checked viewer available.
    live = "get-log-file.cgi?" + urlencode({"log": result})
    links = f'<a href="{escape(live)}">Open live rerun log</a>'
    try:
        url, = producer_urls(os.environ["OPENCTI_NATIVE_URL"], os.environ["OPENCTI_SCHEDULE"], "log", str(result))
    except (KeyError, ValueError):
        pass
    else:
        links += f' · <a href="{escape(url)}">Open in dashboard after refresh</a>'
    return response, note, links


def remaster(log, params, env, tests, rule, single):
    header = log.header
    scm = header.get("REPOSITORY_TYPE") or env["REPOSITORY_TYPE"]
    view = header.get("VIEW", "")
    groups = header["CTI_GROUPS"]
    flags = []
    if single:
        buttons = [key for key in params if re.fullmatch(r"(?:remaster|alt_master|master)_(?:err|out)", key)]
        if len(buttons) != 1:
            raise ValueError("Select one baseline action.")
        button = buttons[0]
        kind = button.rsplit("_", 1)[1]
        _, _, _, _, targets = case_layout(log, tests[0])
        saved = targets.get(kind)
        if not saved or not (saved.missing if button.startswith("master_") else saved.diff):
            raise ValueError("Reopen this case and select an available baseline action.")
        if button.startswith("alt_master_"):
            parent = saved.parent
            value = params.get("path_alt_master_" + kind, "")
            if not parent or not FILE.fullmatch(value) or value.endswith("/"):
                raise ValueError("Select a file in the original master directory.")
            target = Path(parent) / value
            if (target.parent != Path(parent) or target.is_symlink() or target.is_dir()
                    or target.name in ("", ".", "..") or not target.resolve().is_relative_to(Path(groups).resolve())):
                raise PermissionError
            flags.extend(["-master", str(target)])
    else:
        kind = "err,out"
        user, comment = params.get("userid", "").strip(), params.get("comment", "").strip()
        # The retained repository helper interprets a slash in comments as a filename.
        if not NAME.fullmatch(user) or not re.fullmatch(r"[\w .,+:@#()=-]{1,160}", comment):
            raise ValueError("Enter a user ID and a plain-text comment.")
        if rule is not None and user != os.environ["REMOTE_USER"]:
            raise PermissionError
        flags.extend(["-user", user, "-comment", comment])
    command = [env["CTI_HOME"] + "/bin/www/remaster-test.py", *flags, "-type", kind,
               "-view", view, "-scm", scm, "-cti_groups", groups, "-dir", header["TEST_WORK_DIR"], *tests]
    if rule is None:
        return None, shlex.join(command), ""
    from dtm.lib.dtm_classic import ClassicConfig
    config = ClassicConfig(env.get("DTM_CONF") or Path(env["DTM_HOME"]) / "conf/dTM_conf.xml")
    reply = remote(env, config.setting("host"), config.setting("admin"), shlex.join(command))
    return reply, "Remaster request for " + ", ".join(tests) + "\n", ""


def submit(root, action, log, params):
    if action not in ("rerun", "remaster", "case"):
        raise ValueError("Expected a Classic action.")
    single = action == "case"
    if single:
        action = "remaster"
    choice = params.get("submit")
    if not single and choice not in (PREVIEW, "Start " + action):
        raise ValueError("Unknown submit action.")
    preview = not single and choice == PREVIEW
    if params.get("revision") != log.revision:
        return ["Status: 409 Conflict"], page("Summary changed", "Reopen the summary before submitting.")
    env = classic_environment(root)
    tests = [params["test"]] if single else selected(log, params, env)
    for test in tests:
        child_parts(test)
        if test not in log.cases or test.startswith("-") or not FILE.fullmatch(test):
            raise ValueError("Invalid test selection.")
    recipient = params.get("send_log", "")
    if recipient and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+@-]{0,79}", recipient):
        raise ValueError("Enter one mail recipient.")
    rule = None if preview else approved(log, action)
    if rule is not None:
        work = Path(log.header["TEST_WORK_DIR"])
        # Launchers operate on the shared site tree. Do not follow a replaced
        # work directory or unit link into another campaign.
        if (not work.is_absolute() or ".." in work.parts or not within(work, log.roots)
                or work.resolve(strict=True) != work or not work.is_dir()):
            raise PermissionError
        if action == "remaster":
            for test in tests:
                candidate = work / test
                unit = candidate if candidate.is_dir() else candidate.parent
                if unit.resolve(strict=True) != unit or not unit.is_dir():
                    raise PermissionError
    if action == "rerun":
        response, note, link = rerun(log, params, env, tests, rule)
    else:
        response, note, link = remaster(log, params, env, tests, rule, single)
    headers = [f"Set-Cookie: {key}_ck={quote(params[key], safe='')}; Max-Age=7776000; SameSite=Lax; HttpOnly"
               for key in ("send_log", "dtm_pool") if key in params]
    title = "Preview " + action
    if response is not None:
        note += response.stdout
        title = "Rerun submitted" if action == "rerun" else "Remaster command completed"
        if response.returncode:
            headers.insert(0, "Status: 502 Bad Gateway")
            title, link = "Classic command failed", ""
        if recipient:
            message = EmailMessage()
            message["To"] = recipient
            message["Subject"] = f"CTI {action} - {title}"
            message.set_content(note)
            try:
                subprocess.run(["/usr/sbin/sendmail", "-i", recipient], input=message.as_bytes(), timeout=30, check=True)
            except (OSError, subprocess.SubprocessError):
                note += "\nNotification failed. Check the job before retrying."
    return headers, page(title, f"<h2>{title}</h2><pre>{escape(note)}</pre>{link}")
