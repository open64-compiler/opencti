#!/usr/bin/env python3
"""Run the generated rerun with the image's actual Classic TM in isolated tmpfs."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic, sleep
from urllib.parse import urlencode


def main():
    if os.environ.get("TRIAGE_FIXTURE") != "offline" or not Path("/saved/summary.log").is_file():
        raise SystemExit("Use the network-free Docker fixture in check.py.")
    if sys.argv[1:]:
        # The disposable worker replaces only the SSH hop. Restrict it to
        # the expected generated command in this fixture.
        assert sys.argv[1:4] == ["-l", "fixture", "loopback"] and len(sys.argv) == 5
        assert "/opt/cti/bin/TM.pl -nod" in sys.argv[4] and "clean run" in sys.argv[4]
        os.execv("/bin/sh", ["sh", "-c", sys.argv[4]])
    subprocess.run(["tar", "-xzf", "/saved/inputs.tar.gz", "--strip-components=1", "-C", "/fixtures"], check=True)
    subprocess.run(["tar", "-xzf", "/saved/work.tar.gz", "-C", "/tmp"], check=True)
    work = Path("/tmp/work")
    case = "Regression/Reference/D.c"
    log = Path("/tmp/summary.log")
    text = Path("/saved/summary.log").read_text().replace("/export/alpha/fri", "/tmp")
    # Imported logs can carry -x overrides. TM would otherwise clean the original work.
    compile_only = os.environ.get("TRIAGE_COMPILE_ONLY") == "1"
    flags = f'# -x "TEST_WORK_DIR={work}" "LOG={log}" "Regression_Reference_TESTS=B.c"'
    if compile_only:
        flags += ' "RUN_TESTS=false" "LINK_TESTS=false"'
    log.write_text(text.replace("# http:", flags + "\n# http:"))
    revision = sha256(log.read_bytes()).hexdigest()
    policy = Path("/tmp/site.json")
    policy.write_text(json.dumps({"origin": "https://fixture.test", "logs": {str(log): {
        "sha256": revision, "rerun": ["fixture"], "pools": ["Default:loopback"]}}}))
    env = dict(os.environ, CTI_LEGACY_ARTIFACT_ROOTS="/tmp:/fixtures", CTI_HOME="/opt/cti", CTI_USER="fixture",
               CTI_CLASSIC_ACTIONS=str(policy), REMOTE_USER="fixture", HTTP_ORIGIN="https://fixture.test",
               Secure_Shell=__file__)
    fields = {"log": str(log), "revision": revision, "ck_ODF_" + case: "", "submit": "Start rerun",
              "dtm_pool": "Default:loopback"}

    def snapshot():
        return {item: sha256(item.read_bytes()).hexdigest()
                for root in (work / "Regression", Path("/fixtures")) for item in root.rglob("*") if item.is_file()}

    before = snapshot()
    data = urlencode(fields)
    env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/x-www-form-urlencoded", CONTENT_LENGTH=str(len(data)))
    output = subprocess.check_output([sys.executable, "-B", "/src/www/cgi-bin/rerun_test.cgi"],
                                     cwd="/tmp", env=env, text=True, input=data, timeout=30)
    assert "Rerun submitted" in output, output
    logname = re.search(r"Log file: (/tmp/work/rerun\.\d+\.log)", output)[1]
    result = Path(logname)
    deadline = monotonic() + 35
    while not result.is_file() or "# End Time was" not in result.read_text():
        if monotonic() >= deadline:
            raise AssertionError(result.with_suffix(".out").read_text()[-1400:])
        sleep(.1)
    unit = result.with_suffix(".work") / "Regression/Reference"
    assert [p.name for p in unit.glob("*.result")] == ["D.result"], result.read_text()
    verdict = (unit / "D.result").read_text().strip()
    if compile_only:
        # A success tag alone does not tell us whether the program ran.
        assert (unit / "D.compile.sh").is_file() and (unit / "D.o").stat().st_size > 0
        for name in ("D.link.sh", "D", "D.run.sh", "D.out", "D.compare-out.sh", "D.out.diff"):
            assert not (unit / name).exists(), name
        assert verdict == "SuccessExec", verdict
    else:
        assert verdict == "DiffPgmOut" and (unit / "D.out.diff").stat().st_size > 0
    env.update(REQUEST_METHOD="GET", QUERY_STRING=urlencode({"log": str(result), "arg": case}))
    reopened = subprocess.check_output([sys.executable, "-B", "/src/www/cgi-bin/chk_test_errors.cgi"],
                                       cwd="/tmp", env=env, text=True, timeout=30)
    assert "D.compile.sh" in reopened, reopened[:500]
    if not compile_only:
        assert "D.out.diff" in reopened and "D.compare-out.sh" in reopened, reopened[:500]
    assert snapshot() == before and sha256(log.read_bytes()).hexdigest() == revision
    print(json.dumps({"selected": case, "verdict": verdict, "reopened": True, "originals_unchanged": True,
                      "runtime_output": (unit / "D.out").is_file()}))


if __name__ == "__main__":
    main()
