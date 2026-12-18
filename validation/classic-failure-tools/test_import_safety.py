"""Exercise Classic import publication with disposable caches and no site services."""
import errno
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lib.classic_data import read_cache
from lib.classic_exports import publish_import


ROOT = Path(__file__).resolve().parents[2]


class ImportSafety(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="cti-import-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.cache = self.root / "cache/errors.known_failures.cache"
        self.cache.parent.mkdir()
        self.source = self.root / self.cache.name
        self.source.write_text("$Cache_data = {'version' => 8};\n")
        self.backups = [Path(f"{self.cache}.bak{i}") for i in range(1, 8)]
        for i, path in enumerate([self.cache, *self.backups]):
            path.write_text(f"$Cache_data = {{'version' => {i}}};\n")
            path.chmod(0o640)

    def snapshot(self):
        return {p.name: (p.lstat().st_mode, p.read_bytes() if p.is_file() else None)
                for p in self.cache.parent.iterdir() if p.name != f".{self.cache.name}.lock"}

    def publish(self):
        publish_import(self.source, self.cache, read_cache(self.source))

    def test_alias_by_file_identity(self):
        alias = self.root / "alias"
        alias.symlink_to(self.cache.parent, target_is_directory=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "distinct source"):
            publish_import(alias / self.cache.name, self.cache, {})
        self.assertEqual(self.snapshot(), before)

    def test_case_alias_cli(self):
        other = self.root / "CACHE"
        if not other.exists():
            self.skipTest("case-sensitive temporary filesystem")
        self.assertTrue((other / self.cache.name).samefile(self.cache))
        self.cache.write_text("$Cache_data = {'/alpha.log' => {'A.c' => {'ERR_TYPE' => 'FAIL'}}, "
                              "'/beta.log' => {'B.c' => {'ERR_TYPE' => 'FAIL'}}};\n")
        source, target = self.root / "source.sched", self.root / "target.sched"
        for schedule, directory in [(source, other), (target, self.cache.parent)]:
            schedule.write_text(f'$SCHED_Cache_dir="{directory}";\n'
                                'TestInfo->new(OPTIONS=>"/alpha.opt", LOGNAME=>"/alpha.log", '
                                'DAYS=>[qw(mon tue wed thu fri sat sun)]);\n')
        before = self.snapshot()
        result = subprocess.run(
            [sys.executable, "-B", ROOT / "bin/www/import_known_failures.py", "-from", source, "-to", target],
            env={"PATH": os.environ["PATH"], "CTI_HOME": str(ROOT), "WEB_SERVER": socket.gethostname()},
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("distinct source", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_full_disk_during_staging(self):
        create = tempfile.NamedTemporaryFile

        def no_space(*args, **kwargs):
            if kwargs.get("prefix") == ".cti-cache.":
                raise OSError(errno.ENOSPC, "disk full")
            return create(*args, **kwargs)

        before = self.snapshot()
        faults = {"tempfile.NamedTemporaryFile": no_space, "shutil.copyfileobj": OSError(errno.ENOSPC, "disk full"),
                  "os.fsync": OSError(errno.ENOSPC, "disk full")}
        for operation, fault in faults.items():
            with self.subTest(operation=operation), patch("lib.classic_exports." + operation, side_effect=fault):
                for _ in range(7):
                    with self.assertRaises(OSError):
                        self.publish()
                    self.assertEqual(self.snapshot(), before)

    def test_cleanup_warning_after_committed_import(self):
        unlink = Path.unlink

        def fail_cleanup(path, **kwargs):
            if path.suffix == ".oldest":
                raise PermissionError("cleanup denied")
            return unlink(path, **kwargs)

        with patch.object(Path, "unlink", fail_cleanup), patch("sys.stderr", new_callable=io.StringIO) as warning:
            self.publish()
            self.assertIn("Import succeeded", warning.getvalue())
        self.assertEqual(read_cache(self.cache), read_cache(self.source))
        self.assertEqual([read_cache(p)["version"] for p in self.backups], list(range(7)))

    def test_obstructed_backup(self):
        slot = self.backups[3]
        slot.unlink()
        slot.mkdir()
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.snapshot(), before)

    def test_rotation_and_live_rename_failures(self):
        replace = Path.replace
        for destination in [self.backups[3], self.cache]:
            before = self.snapshot()
            failed = False

            def fail_once(path, target):
                nonlocal failed
                if target == destination and not failed:
                    failed = True
                    raise OSError(errno.EIO, "rename failed")
                return replace(path, target)

            with self.subTest(destination=destination), patch.object(Path, "replace", fail_once):
                with self.assertRaises(OSError):
                    self.publish()
                self.assertEqual(self.snapshot(), before)

    def test_success_preserves_modes_and_seven_versions(self):
        self.publish()
        self.assertEqual(read_cache(self.cache), read_cache(self.source))
        self.assertEqual([read_cache(p)["version"] for p in self.backups], list(range(7)))
        self.assertEqual(len(self.snapshot()), 8)
        for path in [self.cache, *self.backups]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
