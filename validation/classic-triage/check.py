"""Compare real Classic callers with the last Perl revision and replay three saved recipes."""
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
BASE = "7a627a297be3a466c10abd6fd39291958c3af55c"
FAILURES = runpy.run_path(str(ROOT / "validation/classic-failure-tools/check.py"))
REF = FAILURES["REF"]
PREFIX = FAILURES["PREFIX"]
LOG, CASE, RERUN, REMASTER = "get-log-file.cgi", "chk_test_errors.cgi", "rerun_test.cgi", "remaster-test.cgi"
PAGES = (LOG, CASE, RERUN, REMASTER)


class Form(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.inputs = {}
        self.buttons = []
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        name = fields.get("name", "")
        if tag == "input" and name and name not in (".cgifields", "revision"):
            if fields.get("type") == "submit":
                self.buttons.append(fields.get("value"))
            else:
                self.inputs[name] = (fields.get("value", ""), "checked" in fields)
        if tag == "a":
            url = urlsplit(fields.get("href", ""))
            self.links.append((Path(url.path).name, {k: v[0] for k, v in parse_qs(url.query).items()}))

    def destinations(self, name):
        return [params for page, params in self.links if page == name]


def unpack(source, root, summary):
    # Only the checked-in fixture. Rebase links into a disposable copy.
    for archive, base in (("inputs.tar.gz", root), ("work.tar.gz", summary.parent)):
        with tarfile.open(source / archive) as bundle:
            for member in bundle:
                path = base / member.name
                assert path.resolve().is_relative_to(base)
                path.parent.mkdir(exist_ok=True, parents=True)
                if member.isdir():
                    path.mkdir(exist_ok=True)
                elif member.isreg():
                    path.write_bytes(bundle.extractfile(member).read())
                elif member.issym():
                    target = (root / member.linkname.lstrip("/")).resolve()
                    assert target.is_relative_to(root / "fixtures")
                    path.symlink_to(target)
                else:
                    raise AssertionError(member.name)


def hashes(*roots):
    return {path: (str(path.readlink()) if path.is_symlink() else sha256(path.read_bytes()).hexdigest())
            for root in roots for path in root.rglob("*") if path.is_symlink() or path.is_file()}


def rerun(source, *, compile_only=False):
    args = ["docker", "run", "--rm", "--network", "none", "--pull=never", "--read-only",
            "--user", "nobody", "--cap-drop", "ALL", "--tmpfs", "/tmp:rw,exec,nosuid,mode=1777",
            "--tmpfs", "/fixtures:rw,noexec,nosuid,mode=1777", "-e", "TRIAGE_FIXTURE=offline",
            "--mount", f"type=bind,source={source},target=/saved,readonly"]
    if compile_only:
        args += ["-e", "TRIAGE_COMPILE_ONLY=1"]
    for name in ("lib", "cti", "tools", "www/cgi-bin", "validation/classic-triage"):
        args += ["--mount", f"type=bind,source={ROOT / name},target=/src/{name},readonly"]
    args += ["--entrypoint", "/usr/bin/python3", FAILURES["IMAGE"], "-B", "/src/validation/classic-triage/worker.py"]
    return json.loads(subprocess.check_output(args, text=True, timeout=90))


def previews(site, env, summary, work, python):
    # Perl always writes rerun.$$.opt even in preview. Point only the
    # preview oracle at a separate empty workspace and stub the dTM identity.
    folder = summary.parent / "preview"
    folder.mkdir(exist_ok=True)
    log = folder / "preview.log"
    log.write_text(summary.read_text().replace(str(work), str(folder)))
    params = {"log": str(log), "revision": sha256(log.read_bytes()).hexdigest(), "submit": "Preview it !",
              "run_view": "None", "dtm_pool": "Default:fixture", "dir": str(folder), "view": "None",
              "cti_groups": str(site.parent / "cases/fixtures/groups"), "scm": "SVN", "userid": "review",
              "comment": "fixture", "ck_CF_" + PREFIX + "B.c": "", "ck_ODF_" + PREFIX + "D.c": ""}
    data = urlencode(params)
    cgi = {**env, "REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/x-www-form-urlencoded",
           "CONTENT_LENGTH": str(len(data)), "SERVER_NAME": "localhost", "SERVER_PORT": "80"}
    runner = REF["python_entry" if python else "execute"]
    for name in (RERUN, REMASTER):
        cgi["SCRIPT_NAME"] = "/cgi-bin/" + name
        output = unescape(runner(site, cgi, str(site / "www/cgi-bin" / name), post=data))
        if name == RERUN:
            assert "TM.pl -nod" in output and "-nomail clean run" in output, output
            if python:
                options = (folder / "expected.opt").read_text()
                assert options in output and not list(folder.glob("rerun.*.opt")), output
            else:
                saved, = folder.glob("rerun.*.opt")
                saved.rename(folder / "expected.opt")
        else:
            for part in ("remaster-test.pl", "-type err,out", "-user review", "-scm SVN",
                         "-dir " + str(folder), PREFIX + "B.c", PREFIX + "D.c"):
                assert part in output, output


def browser_selection(site, env, cases):
    # The first two pairs share real registry abbreviations, the third has
    # two unregistered labels. None should select its neighbour.
    groups = [("PASSES", "pass"), ("COMPILATION FAILURES", "compile"), ("CADVISE FAILURE", "cadvise"),
              ("PRERUNHOOK ERRORS", "pre"), ("POSTRUNHOOK ERRORS", "post"),
              ("SITE A", "site1"), ("SITE B", "site2")]
    log = cases / "groups.log"
    log.write_text("# TOTAL TESTS=7, PASS=1, FAIL=6\n" + "".join(
        f"# Total Number of {group} = 1\nRegression/Unit/{name}.c\n" for group, name in groups))
    forms = []
    for name in (RERUN, REMASTER):
        output = REF["request"](site, env, name, {"log": log})
        path = cases / (name + ".html")
        path.write_text(output[output.index("<!doctype"):])
        forms.append(path)
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    browser = dict(os.environ)
    if chrome.is_file():
        browser.setdefault("CTI_CHROME_PATH", str(chrome))
    subprocess.run(["node", HERE / "browser.cjs", *forms], env=browser, check=True, timeout=90)


def exercise(root):
    epoch = json.loads((REF["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    site, env, cases, schedule, _, cache = FAILURES["ANNOTATIONS"]["deployment"](root, epoch)
    with (root / "FixtureClock.pm").open("a") as stub:
        stub.write("\npackage main; sub get_dtm_server { 'fixture' } sub get_dtm_admin { 'review' } 1;\n")
    pages = site / "www/cgi-bin"
    env.update(CT="/bin/true", CAT="/bin/cat", Secure_Shell="/bin/false", REPOSITORY_TYPE="SVN",
               CTI_SESSION_LINKS_URL="/session-links.json")
    source = REF["REFERENCE"] / "alpha/fri"
    summary = cases / "alpha/fri/summary.log"
    unpack(source, cases, summary)
    summary.write_text(summary.read_text().replace("/fixtures/groups", str(cases / "fixtures/groups")))
    work = summary.parent / "work"
    if not (work / "TMEnv").exists():
        (work / "TMEnv").write_text('export EXT_TO_FE="c:cc"\n')
    (summary.parent / "summary.log.tmout").write_text("TM output\n")
    protected = (work, cases / "fixtures", source)
    before = hashes(*protected)
    digest = summary.read_bytes()

    def get(name, **params):
        return REF["request"](site, env, name, params)

    report = Form(get("show-failures.cgi", sched=schedule, old_log="OK"))
    assert {"log": str(summary)} in report.destinations(LOG)
    assert any(p["log"] == str(summary) for p in report.destinations(CASE))
    shutil.copy2(ROOT / "www/cgi-bin" / FAILURES["EDIT"], pages)
    editor = Form(get(FAILURES["EDIT"], sched=schedule, opt=cases / "reference.opt", view="alpha",
                      day="fri", log=summary, cache_dir=cache.parent))
    links = editor.destinations(CASE)
    assert len(links) == 4
    expected = {}
    for python in (False, True):
        for name in PAGES:
            if python:
                shutil.copy2(ROOT / "www/cgi-bin" / name, pages)
            else:
                (pages / name).write_bytes(subprocess.check_output(
                    ["git", "show", f"{BASE}:www/cgi-bin/{name}"], cwd=ROOT))
        html = get(LOG, log=summary, details="20")
        assert ('data-catalog="/session-links.json"' in html) is not python
        log = Form(html)
        assert log.destinations("get-file.cgi")
        captured = {}
        for name in (RERUN, REMASTER):
            assert log.destinations(name) == [{"log": str(summary)}]
            for options in ({}, {"ALL": "1", "show": "2"}, {"show": "all"}):
                selection = Form(get(name, **log.destinations(name)[0], **options))
                if options.get("ALL"):
                    # Perl preselected passes. Check that intentional difference
                    # before comparing the remaining fields, buttons and links.
                    for passing in ("A.c", "E.c"):
                        key = "ck_PAS_" + PREFIX + passing
                        assert selection.inputs[key] == ("", not python)
                        selection.inputs[key] = ("", False)
                captured[name, str(options)] = (selection.inputs, selection.buttons, selection.destinations(CASE))
        manual = Form(get(REMASTER))
        captured["manual"] = (manual.inputs, manual.buttons)
        previews(site, env, summary, work, python)
        cases_in_log = log.destinations(CASE)
        assert [entry["arg"] for entry in cases_in_log] == [PREFIX + n + ".c" for n in "AEBCD"]
        captured["links"] = cases_in_log
        names = []
        for params in links:
            output = get(CASE, **params)
            test = params["arg"]
            assert ('data-catalog="/session-links.json"' in output) is not python
            assert f"<b>{test}</b>" in output
            stem = Path(test).stem
            for suffix in ("compile.sh", "env", "result"):
                assert f"{stem}.{suffix}" in output, (test, suffix)
            if Path(test).name not in names:
                names.append(Path(test).name)
        if python:
            for key, value in expected.items():
                assert captured[key] == value, (key, captured[key], value)
        else:
            expected = captured
    browser_selection(site, env, cases)
    replay = FAILURES["replay"](names)
    attempt = rerun(source)
    compiled = rerun(source, compile_only=True)
    assert hashes(*protected) == before and summary.read_bytes() == digest
    return {"perl_reference": BASE, "pages": list(PAGES), "matched_log_cases": len(cases_in_log),
            "matched_action_forms": len(captured) - 1, "matched_editor_detail_links": len(links),
            "matched_previews": ["rerun_selection_and_flags", "remaster_targets_and_options"],
            "browser_selection": {"forms": [RERUN, REMASTER], "distinct_groups": 7, "failures_only": True},
            "no_public_session_catalog_required": True, "replay": replay, "classic_tm_rerun": attempt,
            "classic_tm_compile_only": compiled, "protected_evidence_unchanged": True}


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(HERE))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful() or result.skipped:
        raise SystemExit(1)
    with TemporaryDirectory() as folder:
        print(json.dumps({**exercise(Path(folder).resolve()), "unit_checks": result.testsRun}, indent=2))
