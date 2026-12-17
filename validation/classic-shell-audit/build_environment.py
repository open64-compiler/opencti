"""Verify the remaining repository-backed Classic build and scratch paths."""

import argparse
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

from collection_scripts import run_driver, verdict
from generated_hooks import REGRESSION, option, regression_setup
from immediate_hooks import write_hook
from option_layers import perl, values, write


def invoke(args, cwd, env=None):
    return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, timeout=35)


def executable(path, script):
    path = write(path, script)
    path.chmod(0o755)
    return path


def gcc_case(root):
    return regression_setup(root, ("first",))


def include_paths(root, home):
    unit = gcc_case(root)
    source = unit / "Src"
    workspace = root / "site include's [1]"
    write(source / "local 0/header.h", '#define SENTENCE "ran test"\n')
    write(workspace / "0/+DD64/second.h", "#define ENROLLED 1\n")
    write(source / "first.c", '#include <stdio.h>\n#include "header.h"\n#include "second.h"\n'
          'int main(void) { puts(SENTENCE); return ENROLLED != 1; }\n')
    opts = {
        "INCLUDE_PATH": shlex.join(["local ${OPT_LEVEL}", "$WRKROOT/${OPT_LEVEL}/$DATA_MODE"]),
        "WRKROOT": str(workspace),
        "OPT_LEVEL": "0",
    }
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides=opts)
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    assert (work / REGRESSION / "first.out").read_text() == "ran test\n"
    return "GCC expanded every named variable in relative and rooted include directories, keeping spaces and punctuation in each argument"


def library_paths(root, home):
    unit = gcc_case(root)
    workspace = root / "extra libs's [1]"
    libs = unit / "Src/local 0 libraries"
    absolute = workspace / "0/+DD64"
    for library, function, answer in ((libs, "left", 3), (absolute, "right", 4)):
        source = write(library / f"{function}.c", f"int {function}(void) {{ return {answer}; }}\n")
        assert invoke(["/usr/bin/gcc", "-c", source, "-o", library / f"{function}.o"], root).returncode == 0
        assert invoke(["/usr/bin/ar", "rcs", library / f"lib{function}.a", library / f"{function}.o"],
                      root).returncode == 0
    write(unit / "Src/first.c", '#include <stdio.h>\nint left(void); int right(void);\n'
          'int main(void) { puts("ran test"); return left() + right() != 7; }\n')
    opts = {
        "LIBS_PATH": shlex.join(["local $OPT_LEVEL libraries", "-L", "${WRKROOT}/$OPT_LEVEL/${DATA_MODE}"]),
        "LIBS": "-lleft -lright",
        "WRKROOT": str(workspace),
        "OPT_LEVEL": "0",
    }
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides=opts)
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    return "GCC expanded every named variable in relative and explicit -L directories and linked both static libraries"


def replay_arguments(root, home):
    gcc_case(root)
    trace = root / "argv.jsonl"
    gcc = executable(root / "record-gcc", f'''#!/usr/bin/python3
import json
import os
import re
import sys
with open({str(trace)!r}, "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
os.execv("/usr/bin/gcc", ["gcc", *sys.argv[1:]])
''')
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides={"CC": str(gcc)})
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    payload = "-DREPLAY_VALUE=two words"
    original = work / REGRESSION
    copies = root / "replay copy"
    shutil.copytree(original, copies, symlinks=True)
    saved = (original / "first.result").read_bytes()
    trace.write_text("")
    replay = invoke(["/bin/sh", "first.sh", payload, "-DREPLAY_ANOTHER=7"], copies)
    assert replay.returncode == 0, replay
    compile_, link = [json.loads(line) for line in trace.read_text().splitlines()]
    assert "-c" in compile_ and "-c" not in link
    for arguments in (compile_, link):
        assert arguments[-2:] == [payload, "-DREPLAY_ANOTHER=7"], arguments
    assert (original / "first.result").read_bytes() == saved == b"SuccessExec\n"
    return "a saved top-level recipe forwarded each replay argument intact through both GCC build phases in a copy"


def alternate_linker(root, home):
    gcc_case(root)
    receipt = root / "linker receipt"
    wrapper = executable(root / "linker's tool [1] \"debug\"", "#!/bin/sh\n"
                         f'printf "linked\\n" > {shlex.quote(str(receipt))}\nexec /usr/bin/gcc "$@"\n')
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides={"ALT_LINK_COMPILER": str(wrapper)})
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    assert receipt.read_text() == "linked\n"
    return "the link recipe launched a configured absolute executable with spaces, brackets, and both quote characters"


def data_mode(root, home):
    code = 'use emitScriptUtils; print encode_json(getDataModeFlag());'
    settings = {"DATA_MODE": "+DD64", "DATA_MODE_CHECK": "true"}
    assert values(perl(home, root, code, DATA_MODE_MAPPING="  +DD32/-m32\t+DD64/\t ", **settings)) == ""
    assert values(perl(home, root, code, DATA_MODE_MAPPING="+DD64/-m64 -m64/-m32", **settings)) == "-m64"
    bad = perl(home, root, code, DATA_MODE_MAPPING="+DD32/-m32 +DD64", **settings)
    assert bad.returncode == 17 and "invalid DATA_MODE_MAPPING entry +DD64" in bad.stderr, bad
    return "data-mode mapping selected one exact entry, kept intentional empty flags, and diagnosed malformed entries"


def environment_publication(root, home):
    earlier = write(root / "earlier evidence", "original environment evidence\n")
    options = root / "case.env"
    options.symlink_to(earlier)
    code = 'use emitScriptUtils; emitEnvSaveFile($ARGV[0], "Regression/Probe");'
    observed = perl(home, root, code, options, OPT_LEVEL="0", DATA_MODE="+DD64")
    assert observed.returncode == 0, observed
    assert not options.is_symlink() and 'export OPT_LEVEL="0"' in options.read_text()
    assert earlier.read_text() == "original environment evidence\n"
    options.chmod(0o640)
    observed = perl(home, root, code, options, OPT_LEVEL="1", DATA_MODE="+DD64")
    assert observed.returncode == 0 and options.stat().st_mode & 0o777 == 0o640, observed

    before = options.read_bytes()
    bad = perl(home, root, code, options, OPT_LEVEL="2", DATA_MODE="+DD64", DATA_MODE_MAPPING="+DD64")
    assert bad.returncode == 17 and options.read_bytes() == before, bad
    assert not list(root.glob(".cti-env.*"))
    return "published a complete saved environment without writing through links or replacing the prior snapshot after a failed generation"


def environment_loading(root, home):
    gcc_case(root)
    work, log = run_driver(root, home, REGRESSION, "campaign")
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    original = work / REGRESSION
    for recipe, state in (("first.compile.sh", "missing"), ("first.sh", "fails")):
        copied = root / f"{state} copy"
        shutil.copytree(original, copied, symlinks=True)
        if state == "missing":
            (copied / "first.env").unlink()
        else:
            write(copied / "first.env", "return 1\n")
        files = ("first.err", "first.out", "first.result", "first.o")
        before = {name: (copied / name).read_bytes() for name in files}
        replay = invoke(["/bin/bash", recipe], copied)
        assert replay.returncode != 0 and "Cannot load saved environment ./first.env" in replay.stderr, replay
        assert {name: (copied / name).read_bytes() for name in files} == before
        assert {name: (original / name).read_bytes() for name in files} == before
    return "standalone and top-level Bash replay stopped on unavailable or failed environment imports and preserved prior artifacts"


def replay_time_limit(root, home):
    recipe = executable(root / "phase.compile.sh", "#!/bin/sh\nexit 0\n")
    trace = root / "limit-arguments"
    limiter = executable(root / "limit.sh", "#!/bin/sh\n"
                         f'printf "%s\\n" "$1" >> {shlex.quote(str(trace))}\nshift\nexec "$@"\n')
    snapshot = write(root / "case.env", f'export TIME_LIMIT=3\nexport LIMIT={limiter}\n')
    before = snapshot.read_bytes()
    write(root / "tmp", "earlier scratch evidence\n")
    generated = perl(home, root,
                     'use generateMetaScript; generateMetaScript("case", "driver", {}, $ARGV[0], "compile", "LongCompilation");',
                     recipe.name, CTI_SHELL="/bin/sh", CTI_TOOLDIR="/bin",
                     TIME_LIMIT="3", LIMIT=str(limiter), EXTRA_POST_TIME_LIMIT="*2")
    assert generated.returncode == 0, generated
    for _ in range(2):
        replay = invoke(["/bin/sh", "case.sh"], root)
        assert replay.returncode == 0, replay
    assert trace.read_text().splitlines() == ["-m6", "-m6"]
    assert snapshot.read_bytes() == before
    assert (root / "tmp").read_text() == "earlier scratch evidence\n"
    return "both replays used the scaled limiter argument while the saved environment and existing scratch file stayed intact"


def scratch_provisioning(root, home):
    gcc_case(root)
    work, log = run_driver(root, home, REGRESSION, "campaign")
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    scratch = root / "scratch"
    scratch.mkdir()
    environment = dict(os.environ)
    for line in (work / "TMEnv").read_text().splitlines():
        match = re.fullmatch(r'export ([A-Za-z_][A-Za-z_0-9]*)="(.*)"', line)
        if match:
            environment[match[1]] = match[2]
    code = r'''
BEGIN { *CORE::GLOBAL::time = sub () { 1700000000 } }
use recordTestResult;
use metaDriver;
my ($scratch, $unit, $driver) = @ARGV;
my $candidate = "$scratch/tm.work.$$." . time;
mkdir $candidate or die $!;
open(my $marker, ">", "$candidate/earlier-evidence") or die $!;
print {$marker} "older worker data\n";
close $marker;
$ENV{DTM_USE_REAL_WORKDIR} = "false";
metaDriver($unit, 1, $driver, $scratch);
open(my $verify, "<", "$candidate/earlier-evidence") or die "earlier scratch was lost: $!";
die "earlier scratch was changed" unless <$verify> eq "older worker data\n";
'''
    test = invoke(["/usr/bin/perl", "-I", home / "Scripts/drivers/lib", "-e", code,
                   scratch, REGRESSION, str(home / "Scripts/drivers/meta-driver.pl")], root, environment)
    assert test.returncode == 0, test
    survivors = list(scratch.glob("tm.work.*"))
    assert len(survivors) == 1 and (survivors[0] / "earlier-evidence").is_file()
    return "a worker with a deliberately reused PID/time naming candidate kept earlier scratch and cleaned its own directory"


def scratch_collection_names(root, home):
    unit = gcc_case(root)
    hook = write_hook(root, home, "collect-filenames", '''name='saved
line [1]'
printf '%s\\n' 'literal artifact' > "$2/$name"
ln -s "$name" "$2/literal-link"
printf '%s\\n' "$TEST_WORK_DIR" > "$2/worker-root"
printf '%s\\n' 'earlier transfer evidence' > "$SAVED_TEST_WORK_DIR/earlier-copy"
ln -s earlier-copy "$SAVED_TEST_WORK_DIR/cpio.workdir.1"
''')
    (unit / "tmconfig").write_text(option("PRE_RUN_HOOKS", hook))
    Path("/tmp/dTM").mkdir(exist_ok=True)
    work, log = run_driver(root, home, REGRESSION, "campaign", overrides={"DTM_USE_REAL_WORKDIR": "false"})
    assert verdict(work, REGRESSION, "first") == "SuccessExec", log
    saved = work / REGRESSION
    name = "saved\nline [1]"
    assert (saved / name).read_text() == "literal artifact\n", log
    assert os.readlink(saved / "literal-link") == name
    assert os.readlink(work / "cpio.workdir.1") == "earlier-copy"
    assert (work / "earlier-copy").read_text() == "earlier transfer evidence\n"
    assert not Path((saved / "worker-root").read_text().strip()).exists()
    replay = root / "scratch replay copy"
    shutil.copytree(saved, replay, symlinks=True)
    assert (replay / "literal-link").read_text() == "literal artifact\n"
    return "ARM64 worker collection preserved a newline-bearing artifact, its replay symlink, and a previous linked transfer log"


CHECKS = (
    include_paths, library_paths, replay_arguments, alternate_linker, data_mode,
    environment_publication, environment_loading, replay_time_limit, scratch_provisioning,
    scratch_collection_names,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-home", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-build-environment-", dir="/tmp") as tmp:
        root = Path(tmp)
        evidence = {"platform": f"{os.uname().sysname}/{os.uname().machine}"}
        for check in CHECKS:
            location = root / check.__name__
            location.mkdir()
            evidence[check.__name__] = check(location, args.classic_home)
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
