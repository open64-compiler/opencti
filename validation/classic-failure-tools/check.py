"""Compare P2 Classic failure commands in disposable deployments and replay saved failures."""
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from lib.classic_data import read_cache

BASE = "7424474981811d29487e07bad733bcf2b81850fe"
ANNOTATIONS = runpy.run_path(str(ROOT / "validation/classic-annotations/check.py"))
REF = ANNOTATIONS["REFERENCE"]
PREFIX = ANNOTATIONS["PREFIX"]
EDIT = "update_known_failures.cgi"
BULK = "update_all_known_failures.cgi"
REFRESH = "update_cache.cgi"
CGI = ("www/cgi-bin/" + EDIT, "www/cgi-bin/" + BULK, "www/cgi-bin/" + REFRESH)
CLI = "bin/www/import_known_failures"
IMAGE = "opencti:phase0-legacy-ft01-ft03"


class Details(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.editors = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        url = urlsplit(dict(attrs).get("href", ""))
        if tag == "a" and url.path.endswith(EDIT):
            self.editors.append({k: v[0] for k, v in parse_qs(url.query).items()})
        if tag == "a" and url.path.endswith("chk_test_errors.cgi"):
            fields = parse_qs(url.query)
            self.links.append((fields["log"][0], fields["arg"][0]))


def replay(names):
    # Use the pinned reference's original interpreter, limiter and comparator.
    # The archives stay read-only. Each replay extracts into its own tmpfs.
    source = REF["REFERENCE"] / "alpha/fri"
    expected = json.loads((source / "test-oracle.json").read_text())["expected"]
    assert set(names) == {"B.c", "C.c", "D.c"}
    command = """
set -eu
tar -xzf /saved/inputs.tar.gz --strip-components=1 -C /fixtures
tar -xzf /saved/work.tar.gz -C /tmp
cd /tmp/work/Regression/Reference
mkdir previous
mv B.err C C.o C.out D D.o D.out D.out.diff B.result C.result D.result previous/
for test in "$@"; do
    if "./$test.sh" >"/tmp/$test.replay" 2>&1; then exit 1; fi
    cat "$test.result"
done
grep -q 'retained-known-compile-failure' B.err
test -s D.out.diff
"""
    args = ["docker", "run", "--rm", "--network", "none", "--pull=never", "--read-only",
            "--user", "nobody", "--cap-drop", "ALL", "--tmpfs", "/tmp:rw,exec,nosuid,mode=1777",
            "--tmpfs", "/fixtures:rw,noexec,nosuid,mode=1777", "--mount", f"type=bind,source={source},target=/saved,readonly",
            "--entrypoint", "/bin/bash", IMAGE, "-c", command, "replay", *(Path(n).stem for n in names)]
    result = subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, timeout=90)
    assert result.stdout.splitlines() == [expected[n] for n in names], result.stdout
    return {n: expected[n] for n in names}


def refresh(site, env, target, daily, force, *, python):
    params = {"day": "fri", "file": daily, "sched": target}
    if force:
        params["old_log"] = "OK"
    daily.write_text("$Cache_data = {};\n")
    cgi = {**env, "REQUEST_METHOD": "GET", "QUERY_STRING": urlencode(params),
           "SCRIPT_NAME": "/cgi-bin/" + REFRESH, "SERVER_NAME": "localhost", "SERVER_PORT": "80",
           "GATEWAY_INTERFACE": "CGI/1.1"}
    runner = REF["python_entry" if python else "execute"]
    response = runner(site, cgi, str(site / CGI[2]))
    assert response.startswith("Status: 302") and "show-failures.cgi" in response, response
    data = read_cache(daily)
    assert data["TIME_STAMP"] == "Fri Nov 6", data
    assert data[str(target.parent / "alpha/fri/summary.log")]["STATUS"][0] == (1 if force else 9)
    return data


def extra_checks(site, env, cases, target, source, cache, options):
    # Exercise the real Perl report's POST through the new executable.
    odd = cases / "source ; $literal ' [copy].sched"
    shutil.copy2(source, odd)
    params = {"from_schedule": odd, "to_schedule": target}
    report = site / "www/cgi-bin/show-failures.cgi"
    raw = urlencode(params)
    cgi = {**env, "REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/x-www-form-urlencoded",
           "CONTENT_LENGTH": str(len(raw)), "SCRIPT_NAME": "/cgi-bin/show-failures.cgi",
           "SERVER_NAME": "localhost", "SERVER_PORT": "80", "GATEWAY_INTERFACE": "CGI/1.1",
           "PYTHONPATH": str(ROOT), "CTI_LEGACY_ARTIFACT_ROOTS": str(cases)}
    output = REF["execute"](site, cgi, str(report), post=raw)
    assert "Imported 1 annotations" in output, output
    assert "Imported annotation" in cache.read_text()
    backup = cache.with_name(cache.name + ".bak1")
    before_edit = backup.read_bytes()

    def submit(fields, *, page=EDIT, multipart=False):
        if multipart:
            body = "".join(f'--cti\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                           for k, v in fields.items()) + "--cti--\r\n"
            kind = "multipart/form-data; boundary=cti"
        else:
            body = urlencode(fields, doseq=True)
            kind = "application/x-www-form-urlencoded"
        request = {**cgi, "CONTENT_TYPE": kind, "CONTENT_LENGTH": str(len(body))}
        return REF["python_entry"](site, request, site / "www/cgi-bin" / page, post=body)

    add = {**options, "add": "Add", "comm_" + PREFIX + "C.c": "<safe> & 'literal'"}
    assert submit(add, multipart=True).startswith("Status: 302")
    page = REF["request"](site, env, EDIT, options)
    assert "&lt;safe&gt; &amp; &#x27;literal&#x27;" in page and 'title="Regression"' in page, page[-1600:]
    filtered = REF["request"](site, env, EDIT, {**options, "filterin": "CF"})
    assert PREFIX + "B.c" in filtered and PREFIX + "C.c" not in filtered
    known = REF["request"](site, env, EDIT, {k: v for k, v in options.items() if k not in ("day", "log", "prev_day", "prev_log")})
    assert "ck_delete_" + PREFIX + "C.c" in known and "comm_" not in known
    selected = [f"{cases / bucket / 'fri/summary.log'},{PREFIX}D.c" for bucket in ("alpha", "beta")]
    bulk = {"file": cache, "sched": target, "day": "fri", "comments": "Both", "add": "Add", "day_failures": selected}
    def revision(page, params):
        return REF["EditorFields"](REF["request"](site, env, page, params)).hidden["revision"]

    bulk["revision"] = revision(BULK, bulk)
    assert submit(bulk, page=BULK).startswith("Status: 302")
    assert sum(row[-2] == "Both" for row in ANNOTATIONS["read_classic"](site, env, cache, cases)) == 2
    assert backup.read_bytes() == before_edit

    before = cache.read_bytes()
    bulk["revision"] = revision(BULK, bulk)
    add["revision"] = revision(EDIT, options)
    outside = cases.parent / "external.sched"
    shutil.copy2(target, outside)
    dynamic = cases / "dynamic.sched"
    dynamic.write_text('die "Executable schedule";\n' + target.read_text())
    for override in ({"day": "noday"}, {"log": cases / "beta/fri/summary.log"}, {"cache_dir": cases},
                     {"sched": outside}, {"sched": dynamic},
                     {"add_opt": "rd_add_pattern", "pattern_name": "["}, {"comm_unknown": "bad"}):
        assert submit({**add, **override}).startswith("Status: 400")
    assert submit({**bulk, "day_failures": selected + ["bogus"]}, page=BULK).startswith("Status: 400")
    log = options["log"]
    saved_log = log.read_bytes()
    log.write_text("# no failures\n")
    assert submit(add).startswith("Status: 409")
    log.write_bytes(saved_log)
    assert cache.read_bytes() == before
    saved = cache.with_name("private original")
    cache.rename(saved)
    cache.symlink_to(saved)
    assert submit(add).startswith("Status: 400") and saved.read_bytes() == before and cache.is_symlink()
    cache.unlink()
    saved.rename(cache)
    cache.write_text('die "Unexpected cache";\n')
    assert submit(add).startswith("Status: 400") and cache.read_text().startswith("die")
    cache.write_bytes(before)
    ambiguous = cases / "ambiguous.sched"
    ambiguous.write_text(target.read_text().replace("second.opt", "reference.opt"))
    shared = cases / "shared.sched"
    shared.write_text(target.read_text().replace("/beta/", "/alpha/"))
    empty = cases / "unmatched.sched"
    empty.write_text(target.read_text().replace("reference.opt", "other.opt"))
    for src, dst, host in [(target, target, env["WEB_SERVER"]), (source, ambiguous, env["WEB_SERVER"]),
                           (source, shared, env["WEB_SERVER"]), (source, empty, env["WEB_SERVER"]),
                           (source, target, "unrelated.invalid")]:
        args = [site / (CLI + ".py"), "-from", src, "-to", dst]
        child = subprocess.run(args, env={**env, "WEB_SERVER": host, "PYTHONPATH": str(ROOT)},
                               capture_output=True, timeout=10)
        assert child.returncode == 1 and b"Import failed" in child.stderr and cache.read_bytes() == before
    # Only imports rotate the rollback ring. Check all seven versions.
    for n in range(8):
        cache.write_text(f"$Cache_data = {{'version' => {n}}};\n")
        REF["python_entry"](site, env, site / (CLI + ".py"), "-from", source, "-to", target)
    assert len(list(cache.parent.glob(cache.name + ".bak*"))) == 7
    for number in range(1, 8):
        assert read_cache(Path(f"{cache}.bak{number}"))["version"] == 8 - number

    # Follow the report-generated link rather than reconstructing its query.
    cpp = cases / "C++ & tests.sched"
    cpp.write_text(target.read_text().replace("reference.opt", "C++ & tests.opt"))
    page = REF["request"](site, env, report.name, {"sched": cpp, "old_log": "OK"})
    fields = next(row for row in Details(page).editors if row.get("log") == str(log))
    assert fields["opt"] == str(cases / "C++ & tests.opt") and fields["sched"] == str(cpp)
    assert PREFIX + "C.c" in REF["request"](site, env, EDIT, fields)


def main():
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).parent), pattern="test_*.py")
    regressions = unittest.TextTestRunner().run(suite)
    if not regressions.wasSuccessful() or not regressions.testsRun:
        raise SystemExit(1)
    epoch = json.loads((REF["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    with TemporaryDirectory(prefix="cti-p2-") as folder:
        root = Path(folder).resolve()
        deployment = ANNOTATIONS["deployment"](root, epoch)
        site, env, cases, target, source, cache = deployment
        for name in (*CGI, CLI + ".pl"):
            (site / name).write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=ROOT))
        alpha = cases / "alpha/fri/summary.log"
        options = {"opt": cases / "reference.opt", "view": "alpha", "day": "fri", "cache_dir": cache.parent,
                   "log": alpha, "prev_day": "wed", "prev_log": cases / "alpha/wed/summary.log", "sched": target}
        saved = cache.read_bytes()
        daily = cache.parent / "errors.fri.cache"
        saved_day = daily.read_bytes()
        protected = [*cases.rglob("summary.log"), source, target, cases / "source-cache" / cache.name,
                     *(REF["REFERENCE"] / "alpha/fri").glob("*.gz")]
        hashes = {path: sha256(path.read_bytes()).hexdigest() for path in protected}
        links, edits, refreshed = [], [], []
        for python in (False, True):
            if python:
                for name in (*CGI, CLI + ".py"):
                    shutil.copy2(ROOT / name, site / name)
                (site / (CLI + ".pl")).unlink()
            cache.write_bytes(saved)
            daily.write_bytes(saved_day)
            links.append(sorted(Details(REF["request"](site, env, EDIT, options)).links))
            edits.append(ANNOTATIONS["reference_steps"](*deployment))
            if python:
                assert read_cache(Path(str(cache) + ".bak1"))
            os.utime(alpha, (epoch - 15 * 86400,) * 2)
            refreshed.append([refresh(site, env, target, daily, force, python=python) for force in (False, True)])
            os.utime(alpha, (epoch,) * 2)
        assert links[0] == links[1], links
        for name, expected in edits[0].items():
            assert expected == edits[1][name], (name, expected, edits[1][name])
        assert refreshed[0] == refreshed[1], refreshed
        daily.write_bytes(saved_day)
        extra_checks(site, env, cases, target, source, cache, options)
        names = sorted({Path(test).name for log, test in links[1] if log == str(alpha)})
        results = replay(names)
        assert all(sha256(path.read_bytes()).hexdigest() == digest for path, digest in hashes.items())
        print(json.dumps({"perl_baseline": BASE,
                          "review_regressions_passed": regressions.testsRun - len(regressions.skipped),
                          "review_regressions_skipped": [test.id() for test, _ in regressions.skipped],
                          "matched_edits": list(edits[0]),
                          "matched_refresh": ["outdated", "forced"], "matched_detail_links": len(links[1]),
                          "literal_import_and_backups": True, "report_link_with_literal_plus_and_ampersand": True,
                          "multipart_and_repeated_selections": True,
                          "external_schedules_and_executable_data_rejected": True,
                          "invalid_and_stale_edits_rejected": True, "linked_cache_protected": True,
                          "replay": results, "retained_evidence_unchanged": True}, indent=2))


if __name__ == "__main__":
    main()
