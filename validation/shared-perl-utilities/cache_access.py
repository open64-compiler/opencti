"""Exercise the shared Classic cache with two unprivileged UIDs in a disposable container."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lib.classic_data import read_cache


def shared_refresh(root, updater, *, python):
    schedule = root / "shared.sched"
    cache = root / "cache"
    log = root / "log.fri"
    schedule.write_text(f'$SCHED_Cache_dir="{cache}";\n'
                        f'new TestInfo DAYS=>[qw(fri)], OPTIONS=>"{root}/test.opt", '
                        f'WORKDIR=>"{root}/work.DAY", LOGNAME=>"{root}/log.DAY";\n1;\n')
    schedule.chmod(0o640)
    daily = cache / "errors.fri.cache"
    lock = cache / ".errors.fri.cache.lock"
    env = {**os.environ, "CTI_HOME": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    if python:
        env["CTI_PERL"] = "/nonexistent/cti-perl"
    def refresh(user):
        return subprocess.run([*updater, "-sched", schedule, "-day", "fri", "-forceit"],
                              cwd=root, env=env, user=user, group=12000, extra_groups=[], umask=0o022,
                              timeout=20, capture_output=True)

    for count, user in enumerate((12001, 12002), 1):
        log.write_text(f"# TOTAL TESTS={count},  PASS={count},  FAIL=0\n")
        log.chmod(0o640)
        result = refresh(user)
        assert result.returncode == 0, (user, result.stderr)
        assert read_cache(daily)[str(log)]["STATUS"] == [0, count, count, 0]
        if count == 1:
            original = daily.read_bytes()
    assert stat.S_IMODE(cache.stat().st_mode) == 0o775
    assert stat.S_IMODE(daily.stat().st_mode) == 0o664
    assert any(path.read_bytes() == original for path in cache.glob(daily.name + ".*"))
    if python:
        assert stat.S_IMODE(lock.stat().st_mode) == 0o664
        assert lock.stat().st_uid == 12001 and daily.stat().st_uid == 12002
        # A pre-fix lock owned by another operator must still serialize updates.
        lock.unlink()
        lock.touch()
        lock.chmod(0o644)
        inode = lock.stat().st_ino
        result = refresh(12001)
        assert result.returncode == 0, result.stderr
        assert lock.stat().st_ino == inode and stat.S_IMODE(lock.stat().st_mode) == 0o644
        assert daily.stat().st_uid == 12001
        lock.unlink()
        lock.symlink_to(log)
        before = daily.read_bytes()
        assert refresh(12002).returncode != 0
        assert daily.read_bytes() == before and lock.is_symlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", required=True, type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0 or os.getegid() != 12000:
        parser.error("Run in the isolated Docker fixture with --user 0:12000 and SETUID/SETGID")
    for python, updater in ((False, ["perl", args.oracle / "bin/www/update_cache.pl"]),
                            (True, [ROOT / "bin/www/update_cache.py"])):
        with TemporaryDirectory(prefix="cti-group-cache-", ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            root.chmod(0o770)
            shared_refresh(root, updater, python=python)
            print(f"Passed shared cache refresh by both accounts with {updater[-1]}", flush=True)


if __name__ == "__main__":
    main()
