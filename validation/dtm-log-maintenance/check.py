"""Compare the Python dTM log recycler to the Classic command in scratch trees."""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from validation.retired_perl import oracle_root
JAVA_CHECK = """public class RecycleLogsCheck {
    public static void main(String[] args) throws Exception {
        dTMConfig.initConfig(args[0]);
        System.exit(dTMServer.recycleLogs(args[0]).waitFor());
    }
}
"""


def run(args, *, cwd, env=None, expected=0):
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=45)
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result


def fixture(home, error_name="error.log"):
    logs = home / "log"
    logs.mkdir(parents=True)
    for name in ("bin", "lib"):
        (home / name).mkdir()
    for name in ("lib/DTM_global.env", "lib/DTM_lib.pm",
                 "lib/dtm_logs.py", "lib/dtm_classic.py", "bin/recycle_logs.py"):
        shutil.copy2(REPO / "dtm" / name, home / name)
    template = (REPO / "dtm/conf/dTM_conf.xml").read_text()
    config = home / "test profile.xml"
    config.write_text(template.replace("{CONFIGURE_ctihome}/dtm", escape(str(home)))
                      .replace("{CONFIGURE_dtmserver}", "127.0.0.1").replace("{CONFIGURE_port}", "7123")
                      .replace("{CONFIGURE_auxport}", "7124").replace("{CONFIGURE_rsh}", "/bin/false")
                      .replace("{CONFIGURE_loadmonport}", "7125").replace("{CONFIGURE_admin}", "fixture")
                      .replace("{CONFIGURE_webaccount}", "fixture").replace("host_name1", "127.0.0.1")
                      .replace("host_name2", "127.0.0.2")
                      .replace("<errorlog>error.log</errorlog>", f"<errorlog>{escape(error_name)}</errorlog>"))
    return config, logs


def snapshot(logs):
    return {item.name: (item.read_bytes(), stat.S_IMODE(item.stat().st_mode)) for item in logs.iterdir()}


def compare(root, perl):
    def both(case, files, active=None, error_name="error.log"):
        results = []
        for version in ("classic", "python"):
            home = root / case / version
            config, logs = fixture(home, error_name=error_name)
            for name, data in files.items():
                (logs / name).write_bytes(data)
            if version == "classic":
                shutil.copy2(oracle_root() / "dtm/bin/recycle_logs.pl", home / "bin/recycle_logs.pl")
            command = ([perl, home / "bin/recycle_logs.pl"] if version == "classic"
                       else [sys.executable, "-B", home / "bin/recycle_logs.py", "--config", config])
            environ = {**os.environ, "DTM_CONF": str(config)}
            if active is None:
                run([*command, "10"], cwd=root, env=environ)
            else:
                log = logs / active
                inode = log.stat().st_ino
                with log.open("ab", buffering=0) as live:
                    run([*command, "10"], cwd=root, env=environ)
                    assert log.stat().st_ino == inode
                    live.write(b"next record\n")
            results.append(snapshot(logs))
        assert results[0] == results[1], (case, results)
        return {name: data for name, (data, _) in results[0].items()}

    log = b"running dTM server\n"
    error = b"1234567890"
    generations = {f"server.log.{number}": str(number).encode() for number in range(1, 8)}
    result = both("rollover", {**generations, "server.log": log, "error.log": error}, "server.log")
    assert result == {"server.log": b"next record\n", "error.log": error, "server.log.1": log,
                      "server.log.7": b"7",
                      **{f"server.log.{number}": str(number - 1).encode() for number in range(2, 7)}}
    result = both("gap", {"server.log": log, "server.log.3": b"older", "error.log": log}, error_name="/error.log")
    assert result == {"server.log": b"", "server.log.1": log, "server.log.3": b"older",
                      "error.log": b"", "error.log.1": log}
    result = both("missing log", {"server.log.1": log})
    assert result == {"server.log.1": log}

    config, logs = fixture(root / "legacy-alias")
    legacy_alias = config.parent / "bin/recycle_logs.pl"
    legacy_alias.symlink_to("recycle_logs.py")
    (logs / "server.log").write_bytes(log)
    run([legacy_alias, "10"], cwd=root, env={**os.environ, "DTM_CONF": str(config)})
    assert not (logs / "server.log").read_bytes()
    assert (logs / "server.log.1").read_bytes() == log

    config, logs = fixture(root / "blocked")
    (logs / "server.log").write_bytes(log)
    (logs / "server.log.1").write_bytes(b"prior")
    (logs / "server.log.2").mkdir()
    rejected = run([sys.executable, "-B", config.parent / "bin/recycle_logs.py", "--config", config, "10"],
                   cwd=root, expected=1)
    assert "Expected a regular dTM log backup" in rejected.stderr
    assert (logs / "server.log").read_bytes() == log and (logs / "server.log.1").read_bytes() == b"prior"

    config, logs = fixture(root / "overlapping maintenance")
    payload = log * 65_536
    (logs / "server.log").write_bytes(payload)
    command = [sys.executable, "-B", config.parent / "bin/recycle_logs.py", "--config", config, "10"]
    with subprocess.Popen(command, cwd=root) as first, subprocess.Popen(command, cwd=root) as second:
        assert first.wait(timeout=10) == second.wait(timeout=10) == 0
    assert set(item.name for item in logs.iterdir()) == {"server.log", "server.log.1"}
    assert (logs / "server.log.1").read_bytes() == payload and not (logs / "server.log").read_bytes()

    return {"classic_perl_and_python_backups_and_modes_match": True, "legacy_alias_uses_dtm_conf": True, "keeps_live_log_inode": True,
            "append_descriptor_stays_live": True, "strict_and_independent_size_checks": True,
            "six_backups_and_gaps_match": True, "missing_logs_ignored": True,
            "higher_startup_backup_preserved": True, "overlapping_runs_produce_one_complete_backup": True,
            "classic_log_path_prefix_preserved": True,
            "backup_error_leaves_live_log_and_prior_backup_intact": True}


def java_check(root):
    assert platform.system() == "Linux" and shutil.which("perl") is None
    config, logs = fixture(root / "dTM installation with spaces", error_name="/error.log")
    # The real Java caller uses the default threshold. A sparse file exactly
    # that size exercises the comparison without staging a large archive.
    log = logs / "server.log"
    with log.open("wb") as output:
        output.truncate(500_000_000)
    (logs / "error.log").write_bytes(b"error below the rotation threshold")
    check = root / "RecycleLogsCheck.java"
    check.write_text(JAVA_CHECK)
    classes = root / "classes"
    classes.mkdir()
    run(["javac", "-d", classes, *sorted((REPO / "dtm/src").glob("*.java")), check], cwd=root)
    env = {**os.environ, "DTM_CONF": str(root / "wrong.xml")}
    run(["java", "-cp", classes, "RecycleLogsCheck", config], cwd=root, env=env)
    assert log.stat().st_size == 500_000_000
    assert not (logs / "server.log.1").exists()
    assert (logs / "error.log").read_bytes() == b"error below the rotation threshold"
    log.write_bytes(b"Perl-free rotation in the Linux worker")
    run([sys.executable, "-B", config.parent / "bin/recycle_logs.py", "--config", config, "10"], cwd=root)
    assert not log.read_bytes() and (logs / "server.log.1").read_bytes() == b"Perl-free rotation in the Linux worker"
    assert not (logs / "error.log").read_bytes()
    assert (logs / "error.log.1").read_bytes() == b"error below the rotation threshold"
    return {"platform": f"linux/{platform.machine()}", "perl_available": False,
            "compiled_java_maintenance_calls_python": True, "explicit_config_overrides_legacy_environment": True,
            "installation_and_config_paths_with_spaces": True, "default_threshold_bytes": 500_000_000,
            "log_at_default_threshold_not_rotated": True, "python_rotates_both_logs_with_override": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java-only", action="store_true")
    args = parser.parse_args()
    temp_root = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="cti-dtm-logs-", dir=temp_root) as scratch:
        root = Path(scratch).resolve()
        if args.java_only:
            report = java_check(root)
        else:
            perl = shutil.which("perl")
            assert perl, "Perl is required to run the Classic comparison"
            report = compare(root, perl)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
