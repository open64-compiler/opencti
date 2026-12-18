"""Verify Classic comparison command handling and evidence in isolated copies."""

import argparse
import json
import os
from pathlib import Path
import sys
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, regression_setup
from option_layers import write
from remote_recipes import executable

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from validation.retired_perl import oracle_root
from script_invocation import MERGED_OUTPUT, UNIT as SCRIPT_UNIT, prepare as prepare_script


COMPARE = r'''
generateCompareScript("compare.sh", "case", "case.c", $ARGV[0],
    "case.$ARGV[1]", $ARGV[1], "QUALIFIERS", "EMPTY_MASTER",
    $ARGV[1] eq "err" ? "NoMasterErr" : "NoMasterOut", "FILTERS", "COMPARATOR", "");
'''


def command(args, cwd, env):
    return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, timeout=20)


def tool(root, name, body="#!/bin/sh\nexec cat \"$1\"\n"):
    path = write(root / name, body)
    path.chmod(0o755)
    return path


def setup(root, home, tag="out", *, expected="match\n", output="match\n", **options):
    work = root / "work"
    work.mkdir(parents=True)
    source = root / "suite [copy]" / "Src"
    source.mkdir(parents=True)
    master = write(source.parent / "Masters" / f"case.{tag}", expected)
    write(work / f"case.{tag}", output)
    env = {
        **os.environ, "CTI_HOME": str(home), "CTI_SHELL": "/bin/sh",
        "CTI_PERL": "/usr/bin/perl", "CTI_TOOLDIR": "/bin", "EXT_TO_FE": "c:CC",
        "MASTER_FILE_PATH": "../Masters", "EMPTY_MASTER": "false", "LC_ALL": "C",
        "COMPARATOR": "errDiff.pl" if tag == "err" else "outDiff.pl", **options,
    }
    build = command(["/usr/bin/perl", "-I", home / "Scripts/drivers/lib",
                     "-MgenerateCompareScript", "-e", COMPARE, source, tag], work, env)
    assert build.returncode == 0, build
    return work, master, env


def compare(work, env, *args):
    return command(["/bin/sh", "compare.sh", *args], work, env)


def result(work):
    return (work / "case.result").read_text().strip()


def staged_work(work):
    staging, = work.glob(".cti-compare-work.*")
    return staging


def diagnostic_filter_list(root, home):
    unit = regression_setup(root, ("first",))
    filters = [tool(root, "diagnostic 'first'.sh", "#!/bin/sh\nprintf 'first stage\\n'\n"),
               tool(root, "diagnostic last.sh", '#!/bin/sh\nexec sed "s/first stage/normalized/" "$1"\n')]
    write(unit / "Src/first.c", '#error "fixture diagnostic"\n')
    write(unit / "Masters/first.err", "normalized\n")
    rel = [os.path.relpath(path, home / "Scripts/utils") for path in filters]
    write(unit / "Src/first.tmconfig", 'CT_DIFF=true\nCT_NEG=true\n'
          'RUN_TESTS=false\nLINK_TESTS=false\nERROR_FILTERS="' + shlex.join(rel) + '"\n')
    work, log = run_driver(root, home, REGRESSION, "campaign")
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    assert "fixture diagnostic" in (work / REGRESSION / "first.raw.err").read_text()
    assert (work / REGRESSION / "first.err").read_text() == "normalized\n"
    return "the GCC diagnostic driver passed two quoted filters in order and retained the raw diagnostic"


def script_filter_list(root, home):
    prepare_script(root, check_exit=False)
    filt = tool(root, "script's output filter.sh", "#!/bin/sh\nexec cat \"$1\"\n")
    relative = os.path.relpath(filt, home / "Scripts/utils")
    group_config = root / "groups/ScriptSuites/tmconfig"
    group_config.write_text(group_config.read_text() + 'OUTPUT_FILTERS="' + shlex.quote(relative) + '"\n')
    work, log = run_driver(root, home, SCRIPT_UNIT, "campaign")
    assert verdict(work, SCRIPT_UNIT + "/case", "case") == "SuccessExec", log
    assert (work / SCRIPT_UNIT / "case/case.raw.out").read_bytes() == MERGED_OUTPUT
    return "the script driver's output filter preserved a literal apostrophe and spaces and retained raw stdout/stderr"


def absolute_filter(root, home):
    path = tool(root, "external [filter].sh", '#!/bin/sh\nprintf "match\\n"\n')
    work, _, env = setup(root, home, output="raw\n", FILTERS=shlex.quote(str(path)))
    observed = compare(work, env)
    assert observed.returncode == 0 and (work / "case.out").read_text() == "match\n", observed
    return "a comparison used the explicitly configured file outside Scripts/utils"


def absolute_comparator(root, home):
    path = tool(root, "external [compare].sh",
                '#!/bin/sh\ntest "$#" -eq 3 && test "$1" = case.c && cmp -s "$2" "$3"\n')
    work, _, env = setup(root, home, COMPARATOR=str(path))
    observed = compare(work, env)
    assert observed.returncode == 0, observed
    return "an absolute comparator path received exactly the test, output, and master arguments"


def filter_interpreter(root, home):
    shell = tool(root, "configured filter shell", '#!/bin/sh\nexec /bin/sh "$@"\n')
    filt = tool(root, "filter.sh")
    work, _, env = setup(root, home, CTI_SHELL=str(shell),
                         FILTERS=os.path.relpath(filt, home / "Scripts/utils"))
    observed = compare(work, env)
    assert observed.returncode == 0, observed
    return "the generated filter invocation kept the configured shell path as one word"


def comparator_interpreter(root, home):
    perl = tool(root, "configured comparator perl", '#!/bin/sh\ntest "$1" = -w || exit 7\nexec /usr/bin/perl "$@"\n')
    custom = tool(root, "custom comparator.pl", '#!/usr/bin/perl\nexit 0;\n')
    work, _, env = setup(root / "custom", home, CTI_PERL=str(perl), COMPARATOR=str(custom))
    observed = compare(work, env)
    assert observed.returncode == 0, observed
    for name in ("outDiff.pl", "outDiff.py", str(home / "Scripts/utils/outDiff.pl")):
        work, _, env = setup(root / ("stock-" + str(len(list(root.iterdir())))), home,
                             CTI_PERL="/missing/fixture/perl", COMPARATOR=name)
        observed = compare(work, env)
        assert observed.returncode == 0, observed
        recipe = (work / "compare.sh").read_text()
        assert "/Scripts/utils/outDiff.py" in recipe and "/missing/fixture/perl" not in recipe
    return "custom Perl interpreter arguments stayed literal; all stock comparator names selected Python"


def raw_filter_failure(root, home):
    filt = tool(root, "failed first.sh", '#!/bin/sh\nprintf "partial first stage\\n"\nexit 7\n')
    work, master, env = setup(root, home, output="current\n",
                               FILTERS=shlex.quote(os.path.relpath(filt, home / "Scripts/utils")))
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "FilterInternalError", observed
    assert (work / "case.raw.out").read_text() == (work / "case.out").read_text() == "current\n"
    assert (staged_work(work) / "filter.1").read_text() == "partial first stage\n"
    assert master.read_text() == "match\n"
    return "a failed first filter retained its partial output, the raw capture, and the primary file"


def ordered_filter_failure(root, home):
    first = tool(root, "first.sh", '#!/bin/sh\nprintf "complete first stage\\n"\n')
    second = tool(root, "second.sh", '#!/bin/sh\ncat "$1"\nprintf "partial second stage\\n"\nexit 8\n')
    paths = [os.path.relpath(path, home / "Scripts/utils") for path in (first, second)]
    work, _, env = setup(root, home, output="current\n", FILTERS=shlex.join(paths))
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "FilterInternalError", observed
    assert (work / "case.out.filt.1").read_text() == "complete first stage\n"
    assert (staged_work(work) / "filter.2").read_text() == "complete first stage\npartial second stage\n"
    assert (work / "case.out").read_text() == "current\n"
    return "a failed later filter kept completed and partial stages separate in their original order"


def filter_failures(root, home):
    first, later = root / "first", root / "later"
    return {
        "first": raw_filter_failure(first, home),
        "later": ordered_filter_failure(later, home),
    }


def linked_filter_output(root, home):
    filt = tool(root, "filter.sh")
    path = os.path.relpath(filt, home / "Scripts/utils")
    work, _, env = setup(root, home, FILTERS=shlex.join([path, path]))
    previous = write(root / "retained intermediate", "old filtered evidence\n")
    output = work / "case.out.filt.1"
    output.hardlink_to(previous)
    observed = compare(work, env)
    assert observed.returncode == 0 and output.read_text() == "match\n", observed
    assert previous.read_text() == "old filtered evidence\n" and not output.samefile(previous)
    return "publication of an intermediate output replaced the workspace entry and preserved the linked evidence"


def blocked_filter_output(root, home):
    filt = tool(root, "filter.sh")
    work, _, env = setup(root, home, output="current\n",
                         FILTERS=os.path.relpath(filt, home / "Scripts/utils"))
    output = work / "case.out.filt.1"
    write(output / "kept", "earlier evidence\n")
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "FilterInternalError", observed
    assert (work / "case.out").read_text() == "current\n"
    assert sorted(path.name for path in output.iterdir()) == ["kept"]
    assert (output / "kept").read_text() == "earlier evidence\n"
    return "a filter output directory collision retained both the current output and the existing directory"


def missing_saved_master(root, home):
    for tag, expected in (("out", "NoMasterOut"), ("err", "NoMasterErr")):
        work, master, env = setup(root / tag, home, tag=tag)
        master.unlink()
        observed = compare(work, env)
        assert observed.returncode == 1 and result(work) == expected, observed
        assert str(master.parent.name) in observed.stderr, observed
    work, _, env = setup(root / "empty", home, expected="unused\n", output="", EMPTY_MASTER="true")
    assert compare(work, env).returncode == 0
    return "runtime and diagnostic replays reported the lost master with the correct verdict; the explicit empty master still worked"


def failed_comparator(root, home):
    path = tool(root, "failed comparator.sh", '#!/bin/sh\nprintf "partial comparator output\\n"\nexit 7\n')
    work, _, env = setup(root, home, COMPARATOR=os.path.relpath(path, home / "Scripts/utils"))
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "CompareInternalError", observed
    assert (staged_work(work) / "comparator.stdout").read_text() == "partial comparator output\n"
    return "a nonzero custom comparator kept its partial stdout beside the infrastructure verdict"


def malformed_verdict(root, home):
    path = tool(root, "bad comparator.sh", '#!/bin/sh\nprintf "DiffPgmOut\\nunexpected: more detail\\n"\n')
    work, _, env = setup(root, home, COMPARATOR=os.path.relpath(path, home / "Scripts/utils"))
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "CompareInternalError", observed
    assert "unexpected: more detail" in (staged_work(work) / "comparator.stdout").read_text()
    path.write_text('#!/bin/sh\nprintf "DiffPgmOut\\r\\n"\n')
    crlf = compare(work, env)
    assert crlf.returncode == 1 and result(work) == "DiffPgmOut", crlf
    return "a successful comparator with a multiline response retained diagnostics and reported an invalid verdict"


def linked_verdict(root, home):
    work, _, env = setup(root, home, output="different\n")
    retained = write(root / "older verdict", "earlier result\n")
    (work / "case.result").hardlink_to(retained)
    response = write(root / "older reply", "earlier comparator response\n")
    (work / "case.out.res").symlink_to(response)
    observed = compare(work, env)
    assert observed.returncode == 1 and result(work) == "DiffPgmOut", observed
    assert retained.read_text() == "earlier result\n"
    assert response.read_text() == "earlier comparator response\n" and (work / "case.out.res").is_symlink()
    return "a comparison published a new verdict without modifying an older linked result or comparator response"


def blocked_verdict(root, home):
    work, _, env = setup(root, home, output="different\n")
    blocked = write(work / "case.result/retained", "previous failure evidence\n")
    observed = compare(work, env)
    assert observed.returncode == 1 and "Cannot publish comparison verdict" in observed.stderr, observed
    assert sorted(path.name for path in blocked.parent.iterdir()) == ["retained"]
    assert blocked.read_text() == "previous failure evidence\n"
    assert (staged_work(work) / "comparator.stdout").read_text() == "DiffPgmOut\n"
    return "a verdict directory collision left the earlier evidence untouched and retained the new staged verdict"


def alternate_pass(root, home):
    original, master, env = setup(root, home, output="earlier output\n")
    write(original / "case.result", "DiffPgmOut\n")
    work = root / "pass copy"
    shutil.copytree(original, work, symlinks=True)
    alternate = write(root / "-matching input", "match\n")
    observed = compare(work, env, alternate)
    trial, = work.glob(".cti-compare.*")
    assert observed.returncode == 0 and result(trial) == "SuccessExec", observed
    assert result(work) == result(original) == "DiffPgmOut"
    assert alternate.read_text() == master.read_text() == "match\n"
    return "an alternate pass recorded SuccessExec in its own replay while retaining the captured failure"


def alternate_mismatch(root, home):
    original, _, env = setup(root, home)
    write(original / "case.result", "SuccessExec\n")
    work = root / "mismatch copy"
    shutil.copytree(original, work, symlinks=True)
    alternate = write(root / "changed input", "changed\n")
    observed = compare(work, env, alternate)
    trial, = work.glob(".cti-compare.*")
    assert observed.returncode == 1 and result(trial) == "DiffPgmOut", observed
    assert "changed" in (trial / "case.out.diff").read_text()
    assert result(work) == result(original) == "SuccessExec"
    return "an alternate mismatch kept its own result and diff and left the campaign verdict intact"


def alternate_missing(root, home):
    original, _, env = setup(root, home)
    write(original / "case.result", "DiffPgmOut\n")
    work = root / "blocked copy"
    shutil.copytree(original, work, symlinks=True)
    observed = compare(work, env, root / "no alternate input")
    trial, = work.glob(".cti-compare.*")
    assert observed.returncode == 1 and result(trial) == "CompareInternalError", observed
    assert result(work) == result(original) == "DiffPgmOut"
    return "a missing alternate file produced a private CompareInternalError verdict and preserved the campaign failure"


def stock_command(home, lane):
    if lane == "python":
        return ["/usr/bin/python3", "-B", home / "Scripts/utils/diffCompare.py"]
    return ["/usr/bin/perl", oracle_root() / "Scripts/utils/diffCompare.pl"]


def diff_status(root, home):
    paths = root / "bin"
    tool(paths, "diff", '#!/bin/sh\nprintf "worker diff failure\\n" >&2\nexit 2\n')
    current = write(root / "new.out", "new value\n")
    master = write(root / "old.out", "old value\n")
    env = {**os.environ, "PATH": f"{paths}:{os.environ['PATH']}"}
    for lane in ("python", "perl"):
        argv = stock_command(home, lane)
        status = command([*argv, "case", current, master, "DiffPgmOut"], root, env)
        assert status.returncode == 1 and not status.stdout, status
        assert "worker diff failure" in (root / "new.out.diff").read_text()
    shim = tool(root / "signaled", "python3", '#!/bin/sh\nkill -TERM "$$"\n')
    work, _, replay_env = setup(root / "signal", home)
    replay_env["PATH"] = f"{shim.parent}:{os.environ['PATH']}"
    terminated = compare(work, replay_env)
    assert terminated.returncode == 1 and result(work) == "CompareInternalError", terminated
    return "both stock diff paths kept tool diagnostics and a signaled wrapper reported a comparison error"


def archived_perl_paths(root, home):
    write(root / "-new [copy].err", "first value\n")
    write(root / "-saved [master].err", "previous value\n")
    args = ["case", "-new [copy].err", "-saved [master].err", "DiffCcLdMsg"]
    perl = command([*stock_command(home, "perl"), *args], root, os.environ)
    assert perl.returncode == 0 and perl.stdout == "DiffCcLdMsg\n", perl
    report = root / "-new [copy].err.diff"
    assert "first value" in report.read_text() and "previous value" in report.read_text()
    python = command([*stock_command(home, "python"), *args], root, os.environ)
    assert python.returncode == 0 and python.stdout == perl.stdout, python
    return "the archived Perl comparator took leading dashes, brackets, and spaces literally and matched the Python verdict"


def atomic_diff_report(root, home):
    current = write(root / "new.out", "new value\n")
    master = write(root / "old.out", "old value\n")
    output = root / "new.out.diff"
    for lane in ("python", "perl"):
        retained = write(root / f"{lane} original diff", "earlier diff evidence\n")
        output.hardlink_to(retained)
        argv = stock_command(home, lane)
        status = command([*argv, "case", current, master, "DiffPgmOut"], root, os.environ)
        assert status.returncode == 0 and status.stdout == "DiffPgmOut\n", status
        assert retained.read_text() == "earlier diff evidence\n" and not output.samefile(retained)
        output.unlink()
        write(output / "previous", "directory evidence\n")
        blocked = command([*argv, "case", current, master, "DiffPgmOut"], root, os.environ)
        assert blocked.returncode == 1 and not blocked.stdout, blocked
        assert sorted(path.name for path in output.iterdir()) == ["previous"]
        assert (output / "previous").read_text() == "directory evidence\n"
        shutil.rmtree(output)
    return "both stock comparison paths preserved earlier linked reports and rejected a directory publication target"


def comparator_sidecars(root, home):
    def cycles(value):
        return f"// .... Proc compute : Inst_Cnt = {value} Wt_Cyc_Cnt = {value * 3}\n"

    original, master, env = setup(root / "cycles", home, "err", expected=cycles(50),
                                  output=cycles(30), COMPARATOR="cycleCompare.pl",
                                  CYCLE_COUNT_TESTING="true")
    first = compare(original, env)
    assert first.returncode == 1 and result(original) == "DiffCycDecMsg", first
    sidecar = "case.c.cycdiff"
    earlier_report = (original / sidecar).read_bytes()
    copy = root / "cycle replay copy"
    shutil.copytree(original, copy, symlinks=True)
    alternate = write(root / "alternate.cycles", cycles(90))
    replay = compare(copy, env, alternate)
    assert replay.returncode == 1, replay
    trial, = copy.glob(".cti-compare.*")
    assert result(trial) == "DiffCycIncMsg", replay
    assert (trial / "workspace" / sidecar).read_bytes() != earlier_report
    for workspace in (original, copy):
        assert (workspace / sidecar).read_bytes() == earlier_report
        assert result(workspace) == "DiffCycDecMsg"
    assert master.read_text() == cycles(50) and alternate.read_text() == cycles(90)

    # Site comparators can write to an operand or to a relative dependency.
    custom = tool(root, "compare dependencies.sh", """#!/bin/sh
set -eu
test "$(cat nested/state)" = dependency
test "$(cat alias/state)" = dependency
test "$(cat linked-input)" = linked
test "$(cat "$2")" = alternate
test "$(cat "$3")" = baseline
printf 'private report\\n' > details.log
printf 'changed dependency\\n' > nested/state
printf 'changed linked input\\n' > linked-input
printf 'changed master\\n' > "$3"
printf 'DiffPgmOut\\n'
""")
    work, master, env = setup(root / "dependencies", home, expected="baseline\n", COMPARATOR=str(custom))
    dependency = write(work / "nested/state", "dependency\n")
    (work / "alias").symlink_to("nested", target_is_directory=True)
    (work / "nested/loop").symlink_to("..", target_is_directory=True)
    target = write(root / "linked payload", "linked\n")
    (work / "linked-input").symlink_to(target)
    saved_report = write(work / "details.log", "original report\n")
    alternate = write(root / "alternate.out", "alternate\n")
    replay = compare(work, env, alternate)
    private, = work.glob(".cti-compare.*")
    assert replay.returncode == 1 and result(private) == "DiffPgmOut", replay
    assert (private / "workspace/details.log").read_text() == "private report\n"
    assert (private / "workspace/nested/state").read_text() == "changed dependency\n"
    assert (private / "workspace/case.out.master").read_text() == "changed master\n"
    assert (private / "workspace/linked-input").read_text() == "changed linked input\n"
    assert (work / "linked-input").is_symlink()
    assert dependency.read_text() == "dependency\n" and target.read_text() == "linked\n"
    assert saved_report.read_text() == "original report\n" and master.read_text() == "baseline\n"
    return "isolated the real cycle-count sidecar and copied custom comparator operands and relative dependencies"


def mutating_filter_inputs(root, home):
    first = tool(root, "mutating-first.sh",
                 '#!/bin/sh\nprintf "mutated raw copy\\n" > "$1"\nexit 7\n')
    work, _, env = setup(root / "first", home, output="raw evidence\n", FILTERS=str(first))
    failed = compare(work, env)
    assert failed.returncode == 1 and result(work) == "FilterInternalError", failed
    assert (work / "case.raw.out").read_text() == (work / "case.out").read_text() == "raw evidence\n"
    assert (staged_work(work) / "input.1/case.raw.out").read_text() == "mutated raw copy\n"

    success = tool(root, "first-stage.sh", '#!/bin/sh\nprintf "first stage\\n"\n')
    later = tool(root, "mutating-later.sh",
                 '#!/bin/sh\nprintf "mutated stage copy\\n" > "$1"\nexit 7\n')
    work, _, env = setup(root / "later", home, output="raw evidence\n",
                         FILTERS=shlex.join([str(success), str(later)]))
    failed = compare(work, env)
    assert failed.returncode == 1 and result(work) == "FilterInternalError", failed
    assert (work / "case.raw.out").read_text() == (work / "case.out").read_text() == "raw evidence\n"
    assert (work / "case.out.filt.1").read_text() == "first stage\n"
    assert (staged_work(work) / "input.2/case.out.filt.1").read_text() == "mutated stage copy\n"
    return "kept raw and completed filter stages intact when a failing filter wrote into its input"


def legacy_literal_filter_names(root, home):
    solo = tool(root, "literal's-filter.sh", '#!/bin/sh\nexec sed "s/^raw$/match/" "$1"\n')
    path = os.path.relpath(solo, home / "Scripts/utils")
    work, _, env = setup(root / "literal", home, output="raw\n", FILTERS=path)
    replay = compare(work, env)
    assert replay.returncode == 0 and (work / "case.out").read_text() == "match\n", replay

    quoted = tool(root, "selected first filter.sh", '#!/bin/sh\nexec sed "s/^start$/raw/" "$1"\n')
    settings = f"{shlex.quote(str(quoted))} {path}"
    work, _, env = setup(root / "mixed", home, output="start\n", FILTERS=settings)
    replay = compare(work, env)
    assert replay.returncode == 0 and (work / "case.out").read_text() == "match\n", replay
    assert (work / "case.out.filt.1").read_text() == "raw\n"
    return "accepted a legacy literal apostrophe alone and in an ordered list with a quoted path"


CHECKS = (
    diagnostic_filter_list, script_filter_list, absolute_filter, absolute_comparator,
    filter_interpreter, comparator_interpreter, filter_failures,
    linked_filter_output, blocked_filter_output, missing_saved_master, failed_comparator,
    malformed_verdict, linked_verdict, blocked_verdict, alternate_pass, alternate_mismatch,
    alternate_missing, diff_status, archived_perl_paths, atomic_diff_report,
    comparator_sidecars, mutating_filter_inputs, legacy_literal_filter_names,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-compare-evidence-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {"platform": f"{os.uname().sysname}/{os.uname().machine}"}
        for check in CHECKS:
            location = root / check.__name__
            location.mkdir()
            evidence[check.__name__] = check(location, args.classic_home)
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
