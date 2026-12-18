"""Run stock Classic writes and compare the React workflow on copied evidence."""

from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.classic_annotations import same_diagnostic
from cti.serve import make_server
from cti.store import Store

REFERENCE = runpy.run_path(str(ROOT / "validation/dashboard-metadata/check.py"))
BASE = "c8ebc59fbe61e6868a36c2f08cd9a8e94a9de7f6"
PREFIX = "Regression/Reference/"


def deployment(root, epoch):
    (root / "FixtureClock.pm").write_text(REFERENCE["CLOCK"])
    site, _, _ = REFERENCE["deployment"](root)
    for file in ("www/cgi-bin/update_known_failures.cgi", "www/cgi-bin/update_all_known_failures.cgi",
                 "bin/www/import_known_failures.pl"):
        (site / file).write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{file}"], cwd=ROOT))
    (site / "tools").mkdir()
    shutil.copy2(ROOT / "tools/export-classic-schedule.pl", site / "tools/export-classic-schedule")
    env = {**os.environ, "CTI_HOME": str(site), "DTM_HOME": "", "TZ": "UTC", "FIXTURE_EPOCH": str(epoch),
           "WEB_SERVER": socket.gethostname(), "PERL_HASH_SEED": "0", "PERL_PERTURB_KEYS": "0"}
    cases = REFERENCE["fixtures"](root, epoch)
    target = cases / "reference.sched"
    schedule = target.read_text().replace('reference.opt",VIEW=>"beta"', 'second.opt",VIEW=>"beta"')
    target.write_text(schedule)
    cache = cases / "cache/errors.known_failures.cache"
    cache.write_text(cache.read_text().replace("'COMMENTS' =>", "'ERR_COMM' =>"))
    (cases / "source-cache").mkdir()
    source = cases / "source.sched"
    source.write_text("\n".join(line for line in schedule.splitlines() if 'VIEW=>"beta"' not in line)
                      .replace(str(cases / "cache"), str(cases / "source-cache"))
                      .replace("/alpha/", "/source-alpha/").replace("measured synthetic reference", "import source"))
    source_cache = cases / "source-cache/errors.known_failures.cache"
    source_cache.write_text(cache.read_text().replace("/alpha/", "/source-alpha/")
                            .replace("Phase 0 synthetic known-failure annotation", "Imported annotation"))
    return site, env, cases, target, source, cache


def read_classic(site, env, cache, cases):
    script = "my $entries = CTI_lib::retrieve_cache($ARGV[0]); print JSON::PP->new->utf8->encode($entries)"
    raw = REFERENCE["execute"](site, env, "-MCTI_lib", "-MJSON::PP", "-e", script, str(cache))
    return sorted([Path(log).relative_to(cases).as_posix(), test, value.get("ERR_TYPE", ""),
                   value.get("ERR_MSG"), value.get("ERR_COMM", ""), value.get("ERR_COMM_DATE", "")]
                  for log, tests in json.loads(raw).items() if isinstance(tests, dict)
                  for test, value in tests.items() if isinstance(value, dict))


def reference_steps(site, env, cases, schedule, source, cache):
    alpha = cases / "alpha/fri/summary.log"
    beta = cases / "beta/fri/summary.log"
    params = {"opt": cases / "reference.opt", "view": "alpha", "day": "fri", "cache_dir": cache.parent,
              "log": alpha, "prev_log": cases / "alpha/thu/summary.log", "prev_day": "thu", "sched": schedule,
              "link_back": "http://localhost/cgi-bin/show-failures.cgi"}
    expected = {}

    def edit(name, fields):
        REFERENCE["request"](site, env, "update_known_failures.cgi", {**params, **fields}, post=True)
        expected[name] = read_classic(site, env, cache, cases)

    edit("selected_add", {"add": "Add", "add_opt": "", "comm_" + PREFIX + "C.c": "One failure"})
    edit("same_message_add", {"add": "Add", "add_opt": "rd_add_alike", "comm_" + PREFIX + "B.c": "Shared diagnostic"})
    edit("same_message_delete", {"delete": "Delete", "delete_opt": "rd_delete_alike_msg", "ck_delete_" + PREFIX + "B.c": "on"})
    edit("pattern_add", {"add": "Add", "add_opt": "rd_add_pattern", "pattern_name": "^< actual",
                         "comm_" + PREFIX + "D.c": "Pattern match"})
    edit("same_comment_delete", {"delete": "Delete", "delete_opt": "rd_delete_alike_com", "ck_delete_" + PREFIX + "D.c": "on"})
    edit("missing_diagnostic_add", {"add": "Add", "add_opt": "rd_add_pattern", "pattern_name": "no core dump",
                                    "comm_" + PREFIX + "C.c": "Sample without diagnostic"})
    edit("selected_delete", {"delete": "Delete", "delete_opt": "", "ck_delete_" + PREFIX + "C.c": "on"})

    common = {"day": "fri", "file": cache, "sched": schedule}
    for operation, fields in (
        ("bulk_add", {"add": "Add", "day_failures": f"{alpha},{PREFIX}B.c {beta},{PREFIX}B.c", "comments": "Shared note"}),
        ("bulk_delete", {"delete": "Delete", "known_failures": f"{alpha},{PREFIX}B.c"}),
    ):
        REFERENCE["request"](site, env, "update_all_known_failures.cgi", {**common, **fields}, post=True)
        expected[operation] = read_classic(site, env, cache, cases)

    importer = site / "bin/www/import_known_failures.py"
    if importer.exists():
        REFERENCE["python_entry"](site, env, importer, "-from", str(source), "-to", str(schedule))
    else:
        REFERENCE["execute"](site, env, str(importer.with_suffix(".pl")), "-from", str(source), "-to", str(schedule))
    expected["import"] = read_classic(site, env, cache, cases)
    assert len(expected["import"]) == 1 and expected["import"][0][-2] == "Imported annotation"
    return expected


def diagnostic_comparison(site, env):
    pairs = [
        ("same message", "same message"),
        ("/bin/sh: 1085 Bus error(coredump)", "/bin/sh: 2356 Bus error(coredump)"),
        ("/bin/sh: 1085 Bus error(coredump)", "/bin/sh: 2356 Abort(coredump)"),
        ("/var/tmp/a.s:80: Error: file number less than one", "/var/tmp/b.s:99: Error: file number less than one"),
        ("openCC INTERNAL ERROR: /Mon/wgen42 returned non-zero status 1",
         "openCC INTERNAL ERROR: /Tue/wgen42 returned non-zero status 1"),
        ("retained old diagnostic", "different diagnostic"),
    ]
    program = "print JSON::PP->new->encode([map {!CTI_lib::cmp_err_msg(@$_) ? 1 : 0} @{decode_json($ARGV[0])}])"
    classic = REFERENCE["execute"](site, env, "-MCTI_lib", "-MJSON::PP", "-e", program, json.dumps(pairs))
    assert [same_diagnostic(*pair) for pair in pairs] == json.loads(classic)
    return len(pairs)


def main():
    os.environ["TZ"] = "UTC"
    time.tzset()
    epoch = json.loads((REFERENCE["REFERENCE"] / "clock.json").read_text())["reference_epoch"]
    with TemporaryDirectory(prefix="opencti-classic-annotations-") as directory:
        root = Path(directory).resolve()
        site, env, cases, target, source, cache = deployment(root, epoch)
        diagnostic_pairs = diagnostic_comparison(site, env)
        original = cache.read_bytes()
        expected = reference_steps(site, env, cases, target, source, cache)
        cache.write_bytes(original)
        (root / "expected.json").write_text(json.dumps(expected))
        args = {"legacy_url": "https://classic.example.test/CTI", "classic_schedules": [], "classic_failures": []}
        for name, schedule in (("target", target), ("source", source)):
            for kind, flags in (("schedules", []), ("failures", ["--editable-failures"])):
                output = root / (name + "-" + kind + ".json")
                output.write_text(REFERENCE["execute"](site, env, str(site / "tools/export-classic-schedule"), *flags, str(schedule)))
                args["classic_" + kind].append(f"{name}={output}")

        # A marker proves the request path never loads Classic scripts or executables.
        for executable in (target, source, cache, cases / "source-cache/errors.known_failures.cache"):
            executable.write_text('die "Classic executable must remain outside the request path";\n')
        evidence = {path: sha256(path.read_bytes()).hexdigest() for path in cases.rglob("*") if path.is_file()}
        exports = {path: path.read_bytes() for path in root.glob("*.json")}

        capture = "1" * 64
        log = cases / "alpha/fri/summary.log"
        links = root / "links.json"
        links.write_text(json.dumps({"schema": "cti-dashboard-links/v1", "failures": [
            {"id": capture, "log": str(log), "test": PREFIX + "B.c", "dashboard_url": args["legacy_url"],
             "log_sha256": evidence[log]},
        ]}))
        args["classic_failure_links"] = links
        store = Store.create(root / "state")
        server = make_server(0, store.root, enable_classic_annotations=True, **args)
        thread = Thread(target=server.serve_forever)
        thread.start()
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(chrome).is_file():
            env.setdefault("CTI_CHROME_PATH", chrome)
        assert env.get("CTI_CHROME_PATH"), "Set CTI_CHROME_PATH to an installed Chromium executable"
        local = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with patch("cti.classic_annotations.time", return_value=epoch), patch("cti.classic_failures.time", return_value=epoch):
                browser = subprocess.run(["node", str(HERE / "browser.cjs"), local, str(root), str(cases), capture],
                                         env=env, cwd=ROOT, capture_output=True, text=True, timeout=120)
            assert browser.returncode == 0, browser.stdout + browser.stderr
            observed = json.loads(browser.stdout)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
        assert all(sha256(path.read_bytes()).hexdigest() == value for path, value in evidence.items())
        assert all(path.read_bytes() == value for path, value in exports.items())
        with make_server(0, store.root, enable_classic_annotations=True, **args) as reopened:
            route = reopened.resolver("/v1/classic-annotations/target", "", None)
            assert route.read()["known"][0]["comment"] == "Imported annotation"
            assert route.read()["revision"] == len(expected)
        with make_server(0, store.root, **args) as read_only:
            assert read_only.resolver("/v1/classic-annotations/target", "", None) is None
            assert "/classic-known-failures" not in read_only.routes
            data = read_only.resolver("/v1/classic-failures/target", "", None).read()
            assert "update_all_known_failures.cgi" in data["links"]["known_edit"]
        print(json.dumps({"classic_baseline": BASE, **observed, "isolated_originals_unchanged": True,
                          "annotation_state_survives_restart": True, "classic_fallback_without_opt_in": True,
                          "diagnostic_pairs_matched": diagnostic_pairs}, indent=2))


if __name__ == "__main__":
    main()
