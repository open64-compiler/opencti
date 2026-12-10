"""Check the Python HPT comparator and its compatibility callers."""

import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from check_diff_compare import ENV, PERL, UTILS, invoke

TOOLS = UTILS / "HPT"
TAG = b"Mismatch\n"
INTERNAL = b"CompareInternalError\n"


class HptParity(TestCase):
    def setUp(self):
        if not PERL:
            self.skipTest("Install Perl to run the compatibility comparison.")
        self.directory = TemporaryDirectory(prefix="opencti-hpt-parity-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.env = {**ENV, "CTI_TOOLDIR": str(Path(shutil.which("cp")).parent)}
        self.commands = ([PERL, str(TOOLS / "hptDiffCompare.pl")],
                         [sys.executable, "-B", str(TOOLS / "hptDiffCompare.py")])

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def observe(self, command, current="observed.out", master="master.out", *, tag="Mismatch", env=None):
        report = self.root / (current + ".diff")
        report.unlink(missing_ok=True)
        response = invoke([*command, "case", current, master, tag], self.root, self.env if env is None else env)
        return response, report.read_bytes() if report.exists() else None

    def assert_parity(self, *, current="observed.out", master="master.out", expected=(0, b""), tag="Mismatch", env=None):
        old, new = (self.observe(command, current, master, tag=tag, env=env) for command in self.commands)
        self.assertEqual(old, new)
        self.assertEqual(new[0][:2], expected)
        return new[1]

    def test_primary_match_and_whitespace_mismatch(self):
        self.write("observed.out", b"a b\n")
        self.write("master.out", b"a b\n")
        self.assertEqual(self.assert_parity(), b"")
        self.write("master.out", b"ab\n")
        self.assertIn(b"< a b\n", self.assert_parity(expected=(0, TAG)))

    def test_matching_alternate_clears_diff(self):
        self.write("observed.out", b"candidate\n")
        master = self.write("master.out", b"primary\n")
        alternate = self.write("master.out.known", b"candidate\n")
        self.assertEqual(self.assert_parity(), b"")
        self.assertEqual(master.read_bytes(), b"primary\n")
        self.assertEqual(alternate.read_bytes(), b"candidate\n")

    def test_missing_primary_can_use_alternate(self):
        self.write("observed.out", b"candidate\n")
        self.write("master.out.forward", b"candidate\n")
        self.assertEqual(self.assert_parity(), b"")
        self.assertFalse((self.root / "master.out").exists())

    def test_last_alternate_diff_is_retained_on_failure(self):
        self.write("observed.out", b"candidate\n")
        self.write("master.out", b"primary\n")
        self.write("master.out.known", b"alternate\n")
        self.write("unrelated.out", b"candidate\n")
        report = self.assert_parity(expected=(0, TAG))
        self.assertIn(b"> alternate\n", report)

    def test_symlink_chain_uses_the_target_master_directory(self):
        self.write("observed.out", b"candidate\n")
        self.write("original/reference.out", b"primary\n")
        self.write("original/reference.out.alt", b"candidate\n")
        (self.root / "stage").mkdir()
        (self.root / "stage/alias").symlink_to("../original/reference.out")
        (self.root / "master.out").symlink_to("stage/alias")
        self.assertEqual(self.assert_parity(), b"")
        self.assertEqual(os.readlink(self.root / "master.out"), "stage/alias")

    def test_missing_current_invalid_argument_and_missing_tools(self):
        self.write("master.out", b"approved\n")
        self.assertIsNone(self.assert_parity(expected=(1, INTERNAL)))
        self.write("observed.out", b"supplied\n")
        self.assertIsNone(self.assert_parity(expected=(1, INTERNAL), tag=""))
        env = {key: value for key, value in self.env.items() if key != "CTI_TOOLDIR"}
        self.assertIsNone(self.assert_parity(expected=(1, INTERNAL), env=env))

    def test_empty_dev_null_master(self):
        self.write("observed.out", b"")
        self.assertEqual(self.assert_parity(master="/dev/null"), b"")

    def test_both_wrappers_select_python_or_fall_back(self):
        self.write("observed.out", b"supplied\n")
        self.write("master.out", b"approved\n")
        without_python = self.root / "legacy-bin"
        without_python.mkdir()
        for name in ("diff", "sh"):
            (without_python / name).symlink_to(shutil.which(name))
        python_path = str(Path(sys.executable).resolve().parent) + os.pathsep + self.env["PATH"]
        for wrapper, tag in (("hptOutDiff.pl", b"DiffPgmOut\n"), ("hptErrDiff.pl", b"DiffCcLdMsg\n")):
            with self.subTest(wrapper=wrapper):
                results = []
                for env in (
                    {**self.env, "PATH": python_path, "CTI_PERL": str(self.root / "no-perl")},
                    {**self.env, "PATH": str(without_python), "CTI_PERL": PERL},
                ):
                    report = self.root / "observed.out.diff"
                    report.unlink(missing_ok=True)
                    response = invoke([PERL, str(TOOLS / wrapper), "case", "observed.out", "master.out"],
                                      self.root, env)
                    self.assertEqual(response[:2], (0, tag))
                    results.append((response, report.read_bytes()))
                self.assertEqual(*results)

    def test_python_treats_paths_with_spaces_literally(self):
        self.write("with space.out", b"candidate\n")
        self.write("refs/master with space.out", b"primary\n")
        self.write("refs/master with space.out.alt", b"candidate\n")
        self.assertEqual(self.observe(self.commands[1], "with space.out", "refs/master with space.out"),
                         ((0, b"", b""), b""))


if __name__ == "__main__":
    main()
