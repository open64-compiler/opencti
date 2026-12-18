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
from validation.retired_perl import oracle_root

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
BINARY_ALIASES = {
    "dtm_runUTM.pl": "dtm_runUTM.py", "dtm_killPS.pl": "dtm_killPS.py",
    "cleanup_by_day.pl": "cleanup_workdirs.py", "recycle_logs.pl": "recycle_logs.py",
}


def check(archived_image):
    for name in RETIRED:
        assert not (ROOT / name).exists() and not (ROOT / name).is_symlink(), name
        assert (oracle_root() / name).is_file(), name
    for name, target in BINARY_ALIASES.items():
        path = ROOT / "dtm/bin" / name
        assert path.readlink() == Path(target)
        assert path.resolve().read_bytes().startswith(b"#!/usr/bin/env python3")
    assert (ROOT / "dtm/bin/get_sys_info.pl").is_file()
    assert b"HP-UX" in (ROOT / "dtm/bin/get_sys_info.pl").read_bytes()

    with TemporaryDirectory(prefix="cti-comparator-dispatch-") as directory:
        work = Path(directory)
        (work / "observed").write_bytes(b"observed\n")
        master = work / "master"
        master.write_bytes(b"expected\n")
        for name, verdict in (
            ("outDiff", "DiffPgmOut"), ("errDiff", "DiffCcLdMsg"),
            ("HPT/hptOutDiff", "DiffPgmOut"), ("HPT/hptErrDiff", "DiffCcLdMsg"),
        ):
            installed = Path("/opt/cti/Scripts/utils") / (name + ".py")
            assert installed.is_file() != archived_image, installed
            for suffix in (".pl", ".py"):
                for prefix in ("", "/opt/cti/Scripts/utils/"):
                    cmd = helper(prefix + name + suffix, "fixture")
                    result = subprocess.run([*cmd, "case", "observed", "master"], cwd=work,
                                            env={**os.environ, "CTI_HOME": "/opt/cti",
                                                 "CTI_TOOLDIR": "/usr/bin", "CTI_PERL": "/usr/bin/perl"},
                                            capture_output=True, text=True, timeout=10)
                    assert (result.returncode, result.stdout) == (0, verdict + "\n"), (cmd, result)
                    assert (work / "observed.diff").is_file()
                    assert master.read_bytes() == b"expected\n"
        # The old filesystem cleanup used a missing Test_lib namespace.
        # Observe its failure without requesting removal; the Python alias is
        # separately exercised with expiration, keep-list and evidence fixtures.
        config = work / "dTM_conf.xml"
        config.write_text("<dTM><server></server></dTM>")
        result = subprocess.run(["perl", oracle_root() / "dtm/bin/cleanup_by_day.pl",
                                 "-days=5", str(work)], env={**os.environ, "DTM_CONF": str(config)},
                                capture_output=True, text=True, timeout=10)
        assert result.returncode != 0 and "Test_lib::epochsecs" in result.stderr, result
        assert master.read_bytes() == b"expected\n"
        probe = subprocess.run([ROOT / "dtm/bin/get_sys_info.py", "--work-dir", work],
                               capture_output=True, text=True, timeout=10)
        assert probe.returncode == 0, probe
        info = {key.strip(): value.strip() for line in probe.stdout.splitlines()
                for key, sep, value in [line.partition("=")] if sep}
        assert {"Nodename", "Release", "Flavor", "Number of Cores", "Memory", "Disk info"} <= info.keys()
        assert int(info["Number of Cores"]) > 0
    return {"platform": f"{os.uname().sysname}/{os.uname().machine}",
            "worker_comparator_image": "archived" if archived_image else "current",
            "stock_comparator_names_checked": 16, "stock_verdict_and_master_preservation": True,
            "retired_paths_absent": len(RETIRED), "python_binary_aliases": BINARY_ALIASES,
            "archived_cleanup_namespace_failure": True, "current_worker_probe_schema": True,
            "historical_platform_probe_retained": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archived-image", action="store_true")
    print(json.dumps(check(parser.parse_args().archived_image), indent=2))
