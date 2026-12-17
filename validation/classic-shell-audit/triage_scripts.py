"""Exercise generated Classic triage recipes and scratch copy-back in isolation."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from collection_scripts import FIXTURES, run_driver, verdict
from remote_recipes import executable


def replay(work, base, **environment):
    return subprocess.run([f"./{base}.triage.sh"], cwd=work,
                          env={**os.environ, **environment}, capture_output=True, text=True, timeout=20)


def triage_campaign(root, home):
    groups = root / "groups"
    shutil.copytree(FIXTURES / "groups/Regression", groups / "Regression")
    (root / "home").mkdir()
    (groups / "Regression/FT01/tmconfig").write_text("CT_DIFF=true\n")
    application = groups / "Applications/TriageApp/Src"
    application.mkdir(parents=True)
    (application.parent.parent / "tmconfig").write_text("UNIT_DRIVER=application.pl\nTIME_LIMIT=1\n")
    (application / "Makefile").write_text(
        ".PHONY: compile validate\n"
        "compile:\n"
        "\tmkdir -p TriageApp.keep\n"
        "\tprintf '<build><file>%s/application.c</file></build>\\n' \"$$PWD\" > TriageApp.keep/buildlog.xml\n"
        "validate:\n"
        "\t@false\n"
    )
    input_ct = application / "ct"
    input_ct.write_text("test input permissions\n")
    input_ct.chmod(0o600)
    compiler = root / "recording-cc"
    executable(compiler, r'''
case "$HP_BE_DEBUG" in
    KEEP=*)
        keep=$HP_BE_DEBUG
        keep=$(printf '%s\n' "$keep" | sed 's/^KEEP=//; s/:.*//')
        mkdir -p "$keep" || exit 1
        printf '<build><file>%s/fixture.c</file></build>\n' "$PWD" > "$keep/buildlog.xml" || exit 1
        ;;
esac
exec /usr/bin/gcc "$@"
''')
    analyzer = root / "mock analyzer's tool.pl"
    analyzer.write_text(r'''
use strict;
use JSON::PP qw(encode_json);
my %options = @ARGV;
die "expected a saved build log\n" unless -f "$options{'--keep-directory'}/buildlog.xml";
print encode_json({ options => \%options, debug_enabled => exists $ENV{'HP_BE_DEBUG'} }), "\n";
exit($ENV{'TRIAGE_FIXTURE_EXIT'} || 0);
''')

    scratch = Path("/tmp/dTM")
    scratch.mkdir(exist_ok=True)
    prior_scratch = set(scratch.glob("tm.work.*"))
    campaign, log = run_driver(
        root, home, "Applications/TriageApp Regression/FT01 Regression/FT02", "saved",
        overrides={"DTM_USE_REAL_WORKDIR": "false", "TRIAGE": "true", "TRIAGE_SCRIPT": str(analyzer),
                   "CC": str(compiler)},
    )
    assert set(scratch.glob("tm.work.*")) == prior_scratch
    specs = (
        ("Applications/TriageApp", "TriageApp", "ExecErr", "rt", None, "TriageApp.run.sh", "application.c"),
        ("Regression/FT01", "compile_error", "CompileErr", "ct", "compile_error.compare-err.sh",
         "compile_error.run.sh,compile_error.compare-out.sh", "fixture.c"),
        ("Regression/FT02", "runtime_error", "ExecErr", "rt", None,
         "runtime_error.run.sh,runtime_error.compare-out.sh", "fixture.c"),
    )
    results = {}
    for unit, base, tag, kind, compile_scripts, runtime_scripts, source in specs:
        work = campaign / unit
        assert verdict(campaign, unit, base) == tag, log
        buildlog = work / f"{base}.keep/buildlog.xml"
        assert ElementTree.parse(buildlog).findtext("file") == str(work / source)
        status = replay(work, base)
        transcript = work / f"{base}.triage.out"
        assert status.returncode == 0, (base, status, transcript.read_text() if transcript.is_file() else None)
        data = json.loads(transcript.read_text())
        args = data["options"]
        assert data["debug_enabled"] is False
        assert args["--error-type"] == kind and args["--test-directory"] == "."
        assert args.get("--ct-scripts") == compile_scripts and args.get("--rt-scripts") == runtime_scripts
        assert (work / args["--keep-directory"]).resolve() == buildlog.parent.resolve()
        assert verdict(campaign, unit, base) == tag
        results[base] = kind
    assert input_ct.stat().st_mode & 0o777 == 0o600

    original = campaign / "Applications/TriageApp"
    copy = root / "private triage copy"
    shutil.copytree(original, copy, symlinks=True)
    original.rename(root / "original saved workspace")
    prior = root / "retained triage transcript"
    prior.write_bytes(b"earlier analyzer output\n")
    transcript = copy / "TriageApp.triage.out"
    transcript.unlink()
    transcript.hardlink_to(prior)
    failed = replay(copy, "TriageApp", TRIAGE_FIXTURE_EXIT="7")
    assert failed.returncode == 7, failed
    cloned_args = json.loads(transcript.read_text())["options"]
    assert cloned_args["--error-type"] == "rt"
    assert (copy / cloned_args["--keep-directory"]).resolve() == (copy / "TriageApp.keep").resolve()
    assert prior.read_bytes() == b"earlier analyzer output\n"

    transcript.unlink()
    transcript.symlink_to(prior)
    linked = replay(copy, "TriageApp")
    assert linked.returncode == 1 and "Cannot write triage transcript" in linked.stderr, linked
    assert transcript.is_symlink() and prior.read_bytes() == b"earlier analyzer output\n"
    transcript.unlink()
    result = copy / "TriageApp.result"
    result.write_text("unknown verdict with spaces\n")
    unsupported = replay(copy, "TriageApp")
    assert unsupported.returncode == 1 and "Cannot triage this type of error: unknown verdict with spaces" in transcript.read_text()
    result.unlink()
    missing = replay(copy, "TriageApp")
    assert missing.returncode == 1 and "Cannot read saved triage result" in transcript.read_text()
    return {
        "scratch_replay": results,
        "relocated_application": "replayed using the copied keep directory after moving the original workspace",
        "analyzer_exit": "returned 7 and kept the previous hardlinked transcript",
        "linked_transcript": "refused and preserved the original target",
        "unsupported_and_missing_verdicts": "reported without invoking the analyzer",
    }



def external_keep_campaign(root, home):
    shutil.copytree(FIXTURES / "groups/Regression", root / "groups/Regression")
    (root / "home").mkdir()
    keep = root / "configured-keep"
    keep.mkdir()
    original = root / "original-buildlog.xml"
    compiler = root / "recording-cc"
    executable(compiler, f"original={shlex.quote(str(original))}\n" + r'''
keep=$(printf '%s\n' "$HP_BE_DEBUG" | sed 's/^KEEP=//; s/:.*//')
if [ ! -e "$keep/buildlog.xml" ]; then
    printf '<build><file>%s/runtime_error.c</file></build>\n' "$PWD" > "$original" || exit 1
    ln "$original" "$keep/buildlog.xml" || exit 1
fi
exec /usr/bin/gcc "$@"
''')
    analyzer = root / "external-analyzer.pl"
    analyzer.write_text(r'''
use strict;
my %options = @ARGV;
my $file = "$options{'--keep-directory'}/buildlog.xml";
open(my $log, '<', $file) or die "Cannot open $file: $!";
my $xml = do { local $/; <$log> };
my ($source) = $xml =~ m{<file>(.*?)</file>};
if (!defined($source) || !-f $source) {
    print "Source from build log unavailable: $source\n";
    exit 17;
}
print "Source from build log: $source\n";
''')

    saved, log = run_driver(
        root, home, "Regression/FT02", "saved",
        overrides={"DTM_USE_REAL_WORKDIR": "false", "HP_BE_DEBUG": f"KEEP={keep}:NOCOPY",
                   "TRIAGE_SCRIPT": str(analyzer), "CC": str(compiler)},
    )
    work = saved / "Regression/FT02"
    assert verdict(saved, "Regression/FT02", "runtime_error") == "ExecErr", log
    result = replay(work, "runtime_error")
    assert result.returncode == 0, (result, (work / "runtime_error.triage.out").read_text())
    buildlog = keep / "buildlog.xml"
    saved_source = work / "runtime_error.c"
    assert ElementTree.parse(buildlog).findtext("file") == str(saved_source)
    assert f"Source from build log: {saved_source}\n" == (work / "runtime_error.triage.out").read_text()
    old_source = Path(ElementTree.parse(original).findtext("file"))
    assert not old_source.exists() and old_source != saved_source
    assert original.read_text() == f"<build><file>{old_source}</file></build>\n"
    assert not buildlog.samefile(original)
    return "reopened from the configured external directory after scratch removal and preserved the hardlink target"


def literal_relocation(root, home):
    worker = root / "worker[4].copy"
    retained = root / "saved's workspace"
    unit = "Regression/Relocate"
    case = "probe"
    leaf = worker / unit / case
    leaf.mkdir(parents=True)
    keep = leaf / "probe.keep"
    keep.mkdir()
    linked_keep = leaf / "linked.keep"
    linked_keep.mkdir()
    missing_keep = leaf / "missing.keep"
    missing_keep.mkdir()
    buildlog = keep / "buildlog.xml"
    expected = str(retained / unit / "source.c")
    unrelated = str(leaf) + "-old/source.c"
    document = f"<build><file>{leaf}/source.c</file><file>{unrelated}</file></build>\n"
    buildlog.write_text(document)
    buildlog.chmod(0o640)
    original = root / "original XML"
    original.hardlink_to(buildlog)
    (linked_keep / "buildlog.xml").symlink_to(original)
    external = root / "external evidence"
    external.mkdir()
    (external / "buildlog.xml").write_text(document)
    linked_directory = leaf / "linked-directory.keep"
    linked_directory.symlink_to(external, target_is_directory=True)
    external_linked_log = root / "external linked log"
    external_linked_log.mkdir()
    (external_linked_log / "buildlog.xml").symlink_to(original)

    keep_option = shlex.quote(str(keep))
    for number in (1, 2):
        script = leaf / f"{case}.iter_{number}.triage.sh"
        executable(script, f"printf '%s\\n' {keep_option}\n")
    unrelated_script = leaf / "unrelated.triage.sh"
    executable(unrelated_script, f"printf '%s\\n' {keep_option}\n")

    env = {**os.environ, "SAVED_TEST_WORK_DIR": str(retained), "TEST_WORK_DIR": str(worker)}
    for directory in (keep, linked_keep, missing_keep, f"{linked_directory}/./", external_linked_log):
        rewritten = subprocess.run(
            ["/usr/bin/perl", "-I", home / "Scripts/drivers/lib", "-MgenerateTriageScript",
             "-e", 'fixTriageKeepDirectory(@ARGV)', directory, unit, case],
            cwd=leaf, env=env, capture_output=True, text=True, timeout=20,
        )
        assert rewritten.returncode == 0, rewritten
    assert [entry.text for entry in ElementTree.parse(buildlog).findall("file")] == [expected, unrelated]
    assert buildlog.stat().st_mode & 0o777 == 0o640 and original.read_text() == document
    assert (linked_keep / "buildlog.xml").is_symlink()
    assert not (missing_keep / "buildlog.xml").exists()
    assert linked_directory.is_symlink() and (external / "buildlog.xml").read_text() == document
    assert (external_linked_log / "buildlog.xml").is_symlink()
    for number in (1, 2):
        readback = subprocess.check_output([leaf / f"{case}.iter_{number}.triage.sh"], text=True)
        assert readback.strip() == str(retained / unit / "probe.keep")
    assert subprocess.check_output([unrelated_script], text=True).strip() == str(keep)
    return {
        "matched_path": "relocated literally in XML and both iteration recipes",
        "unrelated_path_and_recipe": "preserved",
        "hardlinked_and_symlinked_evidence": "original bytes preserved",
        "missing_buildlog": "left absent",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-triage-review-", dir="/tmp") as work:
        root = Path(work)
        evidence = {
            "platform": f"{os.uname().sysname}/{os.uname().machine}",
            "campaign": triage_campaign(root / "campaign", args.classic_home),
            "external_keep": external_keep_campaign(root / "external", args.classic_home),
            "relocation": literal_relocation(root / "literal", args.classic_home),
        }
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
