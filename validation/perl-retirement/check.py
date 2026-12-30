"""Verify Perl retirement boundaries and stock comparator dispatch on a pinned image."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adapters.native_regression import helper
from cti.classic_driver import _resolve_comparator

RETIRED = (
    "configure.pl", "bin/check_test_times.pl", "bin/generate_SPEC_CTI_options.pl",
    "bin/get_load_info.pl", "bin/show_regressions.pl", "bin/tm-schedule.pl",
    "dtm/bin/dtm.pl", "dtm/bin/getlock.pl", "dtm/bin/releaselock.pl",
    "Scripts/utils/diffCompare.pl", "Scripts/utils/errDiff.pl", "Scripts/utils/outDiff.pl",
    "Scripts/utils/HPT/hptDiffCompare.pl", "Scripts/utils/HPT/hptErrDiff.pl",
    "Scripts/utils/HPT/hptOutDiff.pl", "Scripts/drivers/dummy.pl",
    "Scripts/remove_norecovery_option", "Scripts/utils/display-test.pl",
    "bin/ckill", "bin/www/compare_cache.pl",
)


def check():
    for name in RETIRED:
        assert not (ROOT / name).exists() and not (ROOT / name).is_symlink(), name

    with TemporaryDirectory(prefix="cti-comparator-dispatch-") as directory:
        work = Path(directory)
        (work / "observed").write_bytes(b"observed\n")
        master = work / "master"
        master.write_bytes(b"expected\n")
        for name, verdict in (
            ("outDiff", "DiffPgmOut"), ("errDiff", "DiffCcLdMsg"),
            ("HPT/hptOutDiff", "DiffPgmOut"), ("HPT/hptErrDiff", "DiffCcLdMsg"),
        ):
            for suffix in (".pl", ".py"):
                for prefix in ("", "/opt/cti/Scripts/utils/"):
                    cmd = helper(prefix + name + suffix, "fixture")
                    assert cmd[0].endswith(".py"), cmd
                    resolved = _resolve_comparator(prefix + name + suffix, {"CTI_HOME": str(ROOT)})
                    assert resolved == ROOT / "Scripts/utils" / (name + ".py"), resolved
                    executable = ROOT / cmd[0].removeprefix("/opt/cti/")
                    result = subprocess.run([sys.executable, executable, *cmd[1:], "case", "observed", "master"], cwd=work,
                                            env={**os.environ, "CTI_HOME": str(ROOT),
                                                 "CTI_TOOLDIR": "/usr/bin", "CTI_PERL": "/missing/interpreter"},
                                            capture_output=True, text=True, timeout=10)
                    assert (result.returncode, result.stdout) == (0, verdict + "\n"), (cmd, result)
                    assert (work / "observed.diff").is_file()
                    assert master.read_bytes() == b"expected\n"
        trap = work / "unknown.pl"
        trap.write_text("exit 1")
        assert _resolve_comparator(str(trap), {"CTI_HOME": str(ROOT)}) is None
        probe = subprocess.run([ROOT / "dtm/bin/get_sys_info.py", "--work-dir", work],
                               capture_output=True, text=True, timeout=10)
        assert probe.returncode == 0, probe
        info = {key.strip(): value.strip() for line in probe.stdout.splitlines()
                for key, sep, value in [line.partition("=")] if sep}
        assert {"Nodename", "Release", "Flavor", "Number of Cores", "Memory", "Disk info"} <= info.keys()
        assert int(info["Number of Cores"]) > 0
    return {"platform": f"{os.uname().sysname}/{os.uname().machine}",
            "stock_comparator_names_checked": 16, "stock_verdict_and_master_preservation": True,
            "retired_paths_absent": len(RETIRED),
            "current_worker_probe_schema": True}


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
