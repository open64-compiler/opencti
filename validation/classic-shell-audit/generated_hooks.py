"""Verify generated Classic hook arguments, verdicts and saved replay."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from collection_scripts import FIXTURES, ROOT, log_for, run_driver, verdict
from script_invocation import UNIT as SCRIPT_UNIT, prepare as prepare_script


REGRESSION = "Regression/GeneratedHooks"
APPLICATION = "Applications/GeneratedHooks"
PHASES = {"run": 23, "pre": 31, "compile": 29, "post": 37}
TIMEOUTS = {"run": "LongHook", "pre": "LongIterationHook",
            "compile": "LongCompilation", "post": "LongIterationHook"}
HOOK_SCRIPT = r'''
base=${TESTBASE:-hook}
if [ -f "$base.mode" ]; then read BREAK_AT BREAK_STATUS < "$base.mode"; fi
trace="$base.trace"
printf '%s' "stage:$HOOK_STAGE" >> "$trace"
printf '|<%s>' "$@" >> "$trace"
printf '\n' >> "$trace"
if [ "$HOOK_STAGE" = "$BREAK_AT" ]; then
    printf '%s hook says it failed\n' "$HOOK_STAGE" >&2
    exit "$BREAK_STATUS"
fi
if [ "$HOOK_STAGE" = "$WAIT_AT" ]; then
    sleep 10
fi
'''


def configure_hooks(root, home):
    directory = root / "hooks [CPU]"
    directory.mkdir()
    hooks = {}
    for stage in PHASES:
        path = directory / f"{stage}'s hook.sh"
        path.write_text(f"#!/bin/sh\nHOOK_STAGE={stage}\n" + HOOK_SCRIPT)
        path.chmod(0o755)
        hooks[stage] = os.path.relpath(path, home / "Scripts/utils")
    # Exercise the configured Perl interpreter and its separate warning flag.
    perl = directory / "second's hook.pl"
    perl.write_text(
        'die "Perl warning flag missing" unless $^W;\nmy $base = $ENV{TESTBASE} || "hook";\n'
        'open my $out, ">>", "$base.trace" or die $!;\n'
        'print {$out} "stage:second", map({"|<$_>"} @ARGV), "\\n";\n'
    )
    perl.chmod(0o755)
    hooks["second"] = os.path.relpath(perl, home / "Scripts/utils")
    return hooks


def option(var, *paths):
    # The outer double quotes are tmconfig syntax for one option value.
    # Within that value each path has its own shell-style quoting.
    value = " ".join(shlex.quote(path) for path in paths)
    return f'{var}="{value}"\n'



def regression_setup(root, cases):
    unit = root / "groups" / REGRESSION
    source = unit / "Src"
    source.mkdir(parents=True)
    masters = unit / "Masters"
    masters.mkdir()
    (root / "home").mkdir()
    settings = (FIXTURES / "groups/Regression/tmconfig").read_text()
    (unit.parent / "tmconfig").write_text(settings.replace(
        "FT01 FT02 FT03 FT03NoMaster", "GeneratedHooks",
    ))
    for name in cases:
        (source / f"{name}.c").write_text(
            '#include <stdio.h>\nint main(void) { puts("ran test"); return 0; }\n'
        )
        (masters / f"{name}.out").write_text("ran test\n")
    return unit


def fixture_trace(directory, case="hook"):
    return (directory / f"{case}.trace").read_text().splitlines()


def case_entries(case, iterations=2):
    test = f"{case}.c"
    result = [f"stage:run|<{REGRESSION}>|<{test}>",
              f"stage:second|<{REGRESSION}>|<{test}>"]
    for index in range(1, iterations + 1):
        result += [f"stage:pre|<{index}>|<{REGRESSION}>|<{test}>",
                   f"stage:compile|<{case}>",
                   f"stage:post|<{index}>|<{REGRESSION}>|<{test}>"]
    return result


def replay(work, case, stage, status, *, phase=None, wait=False, hook_status=None, limiter_error=False):
    outcome = "timeout" if wait else "limiter-error" if limiter_error else f"exit-{status}"
    destination = work.parent.parent / f"replay-{stage}-{outcome}"
    shutil.copytree(work, destination, symlinks=True)
    (destination / f"{case}.trace").unlink()
    copied_env = (destination / f"{case}.env").resolve()
    assert copied_env.is_relative_to(destination)
    with copied_env.open("a") as env_file:
        env_file.write(f"\nexport CTI_COLLECT_DATA_LOGDIR={shlex.quote(str(destination / 'collection'))}\n")
        if limiter_error:
            env_file.write('export LIMIT="$LIMIT -invalid-test-fixture-option"\n')
    env = {**os.environ, "BREAK_AT": "" if wait else stage, "BREAK_STATUS": str(hook_status or PHASES[stage]),
           "WAIT_AT": stage if wait else ""}
    suffix = f".iter_1.{phase}" if phase else ""
    result = subprocess.run([destination / f"{case}{suffix}.sh"], cwd=destination, env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == status, result
    expected = "ScriptInternalError"
    if wait:
        expected = TIMEOUTS[stage]
    if limiter_error:
        expected = "LimitInternalError"
        assert not (destination / f"{case}.trace").exists()
    assert (destination / f"{case}.result").read_text().strip() == expected, result
    if stage == "compile" and not wait:
        assert f"exited with status {hook_status or PHASES[stage]}" in (destination / f"{case}.err").read_text()
    assert not list(destination.glob(".cti-hook-status.*"))
    return [] if limiter_error else fixture_trace(destination, case)


def regression(root, home, hooks):
    failures = {f"bad_{stage}": (stage, status) for stage, status in PHASES.items()}
    failures.update({f"{stage}_{status}": (stage, status) for stage in PHASES for status in (142, 143)})
    unit = regression_setup(root, ("passing", *failures))
    setting = (
        option("RUN_TESTS_HOOKS", hooks["run"], hooks["second"])
        + option("PRE_ITERATION_HOOKS", hooks["pre"])
        + option("POST_ITERATION_HOOKS", hooks["post"])
        + option("PRE_COMPILE_HOOKS", hooks["compile"])
        + "MULTIPLE_ITERATIONS=2\nLIMIT_OPTIONS=-s2\n"
    )
    (unit / "tmconfig").write_text(setting)
    # Each testcase uses its own Classic work directory. Hooks derive failure mode
    # from the per-case file or the supplied replay environment.
    for name, (stage, status) in failures.items():
        case_config = unit / "Src" / f"{name}.tmconfig"
        case_config.write_text(f"TEST_AUXFILES={name}.mode\n")
        (unit / "Src" / f"{name}.mode").write_text(f"{stage} {status}\n")
    collection = root / "collection"
    saved, log = run_driver(root, home, REGRESSION, "saved", collection, overrides={
        "DTM_USE_REAL_WORKDIR": "false",
    })
    work = saved / REGRESSION
    assert verdict(saved, REGRESSION, "passing") == "SuccessExec", log
    report = collection / "saved.opt.collect"
    steps_before_failure = {"run": 1, "pre": 3, "compile": 4, "post": 5}
    for case, (stage, status) in failures.items():
        completed = steps_before_failure[stage]
        assert verdict(saved, REGRESSION, case) == "ScriptInternalError", log
        log_text = log_for(report, case)
        assert f"{stage} hook says it failed" in log_text, log_text
        assert f"finished: {status}" in log_text, log_text
        assert (work / f"{case}.trace").read_text().splitlines() == case_entries(case)[:completed]
        assert (work / f"{case}.o").is_file() == (stage == "post")
    assert (work / "passing.trace").read_text().splitlines() == case_entries("passing")

    assert replay(work, "passing", "run", 23) == case_entries("passing")[:1]
    assert replay(work, "passing", "pre", 31) == case_entries("passing")[:3]
    assert replay(work, "passing", "compile", 29, phase="compile") == ["stage:compile|<passing>"]
    assert replay(work, "passing", "post", 37) == case_entries("passing")[:5]
    for stage, steps in steps_before_failure.items():
        for status in (142, 143):
            phase = "compile" if stage == "compile" else None
            trace = replay(work, "passing", stage, status, phase=phase, hook_status=status)
            assert trace == (["stage:compile|<passing>"] if phase else case_entries("passing")[:steps])
    assert replay(work, "passing", "run", 1, wait=True) == case_entries("passing")[:1]
    assert replay(work, "passing", "post", 1, wait=True) == case_entries("passing")[:5]
    assert replay(work, "passing", "compile", 1, wait=True) == case_entries("passing")[:4]
    assert replay(work, "passing", "run", 1, limiter_error=True) == []
    assert verdict(saved, REGRESSION, "passing") == "SuccessExec"
    assert fixture_trace(work, "passing") == case_entries("passing")
    verify_hook_archive(root, saved)


def verify_hook_archive(root, saved):
    sys.path.insert(0, str(ROOT))
    from cti.classic_details import capture_case

    copied = root / "archived work"
    shutil.copytree(saved, copied, symlinks=True)
    unit = copied / REGRESSION
    recipe = unit / "bad_run.sh"
    original_recipe = recipe.read_bytes()
    names = {match.decode("ascii") for match in re.findall(rb"\./(\.cti-hook-[A-Za-z0-9_]{8}\.sh)", original_recipe)}
    assert names
    extra = {path.name for path in unit.glob(".cti-hook-*.sh")} - names
    assert extra
    commented = min(extra)
    linked_name = ".cti-hook-link0001.sh"
    (unit / linked_name).symlink_to(commented)
    recipe.write_bytes(original_recipe + f"\n# ./{commented}\n./{linked_name}\n".encode())
    expected = {name: (unit / name).read_bytes() for name in names}
    pack = root / "react capture"
    (pack / "objects").mkdir(parents=True)
    log = root / "archived-summary.log"
    raw = (root / "saved.tm.log").read_bytes().replace(os.fsencode(saved), os.fsencode(copied))
    log.write_bytes(raw)
    failure = {"test": f"{REGRESSION}/bad_run.c", "type": "MISC SCRIPT ERRORS", "message": "fixture hook failure"}
    for archived_recipe in (recipe.read_bytes(), recipe.read_bytes().replace(
        b'CTI_HOOK_STATUS_FILE="$hook_status_file" ', b""
    )):
        # Accept both the current form and captures made before the limiter fix.
        recipe.write_bytes(archived_recipe)
        capture = capture_case(pack, {"schedule": "generated-hook-fixture"}, str(log), sha256(raw).hexdigest(),
                               raw, failure, (copied,), ())
        hooks = {entry["name"]: entry for entry in capture["artifacts"] if entry["name"].startswith(".cti-hook-")}
        assert hooks.keys() == expected.keys(), hooks
        for name, entry in hooks.items():
            assert entry["status"] == "saved" and entry["role"] == "working"
            assert (pack / "objects" / entry["object"]).read_bytes() == expected[name]
    assert (saved / REGRESSION / "bad_run.sh").read_bytes() == original_recipe


def application_and_script(root, home, hooks):
    app_root = root / "app"
    app_unit = app_root / "groups" / APPLICATION
    (app_unit / "Src").mkdir(parents=True)
    (app_root / "home").mkdir()
    (app_unit.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\n")
    (app_unit / "tmconfig").write_text(
        option("RUN_TESTS_HOOKS", hooks["run"]) + option("PRE_ITERATION_HOOKS", hooks["pre"])
        + option("POST_ITERATION_HOOKS", hooks["post"]) + "MULTIPLE_ITERATIONS=2\n"
    )
    (app_unit / "Src/Makefile").write_text(
        ".PHONY: compile validate\ncompile:\n\t@:\nvalidate:\n\t@: > compare.results\n"
    )
    app_saved, log = run_driver(app_root, home, APPLICATION, "saved")
    assert verdict(app_saved, APPLICATION, "GeneratedHooks") == "SuccessExec", log
    assert fixture_trace(app_saved / APPLICATION) == [
        f"stage:run|<{APPLICATION}>",
        f"stage:pre|<1>|<{APPLICATION}>", f"stage:post|<1>|<{APPLICATION}>",
        f"stage:pre|<2>|<{APPLICATION}>", f"stage:post|<2>|<{APPLICATION}>",
    ]

    script_root = root / "script"
    prepare_script(script_root, check_exit=False)
    script_unit = script_root / "groups" / SCRIPT_UNIT
    with (script_unit / "tmconfig").open("a") as config:
        config.write(option("RUN_TESTS_HOOKS", hooks["run"]))
    script_saved, log = run_driver(script_root, home, SCRIPT_UNIT, "saved")
    assert verdict(script_saved, f"{SCRIPT_UNIT}/case", "case") == "SuccessExec", log
    assert fixture_trace(script_saved / SCRIPT_UNIT / "case") == [f"stage:run|<{SCRIPT_UNIT}>|<case>"]


def literal_arguments(root, home, hooks):
    root.mkdir()
    (root / "probe.env").write_text("")
    unit = "Regression/a workspace's [unit] $HOME"
    test = "source case's [test].c"
    perl = """
my @steps;
emitRunTestsHooks(\\@steps, "RUN_TESTS_HOOKS", $ARGV[0], $ARGV[1], $ARGV[2]);
generateMetaScript("probe", "fixture", {}, @steps);
"""
    interpreter = root / "configured Perl with spaces"
    interpreter.write_text('#!/bin/sh\nexec /usr/bin/perl "$@"\n')
    interpreter.chmod(0o755)
    hook_list = shlex.join([hooks["run"], hooks["second"]])
    env = {**os.environ, "CTI_HOME": str(home), "CTI_PERL": str(interpreter),
           "CTI_SHELL": "/bin/sh", "CTI_TOOLDIR": "/bin", "TIME_LIMIT": "1",
           "LIMIT": f"/bin/bash {home}/Scripts/limit -q -p", "CTI_COLLECT_DATA": "false"}
    subprocess.run(["perl", "-I", str(home / "Scripts/drivers/lib"), "-MgenerateMetaScript",
                    "-e", perl, hook_list, unit, test], cwd=root, env=env, check=True, timeout=15)
    result = subprocess.run([root / "probe.sh"], cwd=root, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result
    assert fixture_trace(root) == [f"stage:{stage}|<{unit}>|<{test}>" for stage in ("run", "second")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    Path("/tmp/dTM").mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="opencti-classic-hooks-", dir="/tmp") as folder:
        root = Path(folder)
        home = args.classic_home.resolve()
        hooks = configure_hooks(root, home)
        literal_arguments(root / "arguments", home, hooks)
        regression(root / "regression", home, hooks)
        application_and_script(root, home, hooks)
    print(json.dumps({
        "platform": f"{os.uname().sysname}/{os.uname().machine}",
        "arguments": "quoted shell and Perl hook paths through the Classic limiter",
        "callers": ["regression", "application", "script"],
        "failed_hooks": {stage: "ScriptInternalError" for stage in PHASES},
        "replay": "exact hook exits, retained diagnostics, and genuine limiter timeout and setup-error verdicts",
        "reserved_exits": "142 and 143 kept ScriptInternalError in all four hook stages",
        "archive": "React captured the selected case's generated hook files for both saved recipe formats",
    }, indent=2))


if __name__ == "__main__":
    main()
