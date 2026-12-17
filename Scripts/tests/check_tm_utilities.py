"""Exercise the Test Manager's two migrated file helpers against the Perl fallback."""

import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from check_diff_compare import ENV, PERL, ROOT, invoke

SCRIPT = ROOT / "Scripts" / "tmUtilities.pl"
CALL = """
use FindBin;
$FindBin::Bin = "$ENV{CTI_HOME}/bin";
require $ARGV[0];
my ($operation, $input) = @ARGV[1, 2];
if ($operation eq "single-line") { print singleLine($input); }
elsif ($operation eq "count-tests") { print countTotalTests($input); }
else { exit 2; }
"""
EMPTY = b"No test found in the selections, Please double check your settings to SELECTIONS\n"


class TestUtilities(TestCase):
    def setUp(self):
        if not PERL:
            self.skipTest("Install Perl to run the compatibility comparison.")
        temp = TemporaryDirectory(prefix="opencti-tm-utilities-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.legacy_path = self.root / "legacy-bin"
        self.legacy_path.mkdir()
        for name in ("awk", "hostname", "sh", "tail", "uname", "wc"):
            executable = shutil.which(name)
            if executable:
                (self.legacy_path / name).symlink_to(executable)
        self.python_path = self.root / "python-bin"
        self.python_path.mkdir()
        (self.python_path / "python3").symlink_to(Path(sys.executable).resolve())

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_perl(self, operation, value, path):
        return invoke(
            [PERL, "-I", str(ROOT / "lib"), "-e", CALL, str(SCRIPT), operation, str(value)],
            self.root, {**ENV, "PATH": path},
        )

    def parity(self, operation, value, expected, *, needs_fallback=False):
        fallback = self.run_perl(operation, value, str(self.legacy_path))
        # Compare a run with Python available to a Perl-only installation.
        path = str(self.python_path)
        if needs_fallback:
            path += os.pathsep + str(self.legacy_path)
        python = self.run_perl(operation, value, path)
        self.assertEqual(python, fallback)
        self.assertEqual(python[:2], expected, python[2])

    def test_skip_list_preserves_order_whitespace_and_bytes(self):
        path = self.write("skip list", b"# header\n \t\n  # another\nGroup/Case  \nentry-\xff\r\nlast")
        expected = b"Group/Case   entry-\xff\r last"
        self.parity("single-line", path, (0, expected))
        self.assertEqual(invoke([sys.executable, "-B", str(SCRIPT.with_suffix(".py")), "single-line", str(path)],
                                self.root, ENV), (0, expected, b""))

    def test_empty_skip_list_and_missing_file(self):
        self.parity("single-line", self.write("skip", b" \t\n# comment\n"), (0, b""))
        self.parity("single-line", self.root / "missing", (2, b""))

    def test_one_unit_counts_newlines_not_records_without_terminator(self):
        self.write("TMmsgs/enumfile.1", b"case/first\ncase/unterminated")
        self.parity("count-tests", self.root, (0, b"1"))

    def test_multiple_units_total_and_ignore_other_artifacts(self):
        self.write("TMmsgs/enumfile.1", b"first\nsecond\n")
        self.write("TMmsgs/enumfile.2", b"third\n")
        self.write("TMmsgs/result.2", b"not a test\n")
        self.parity("count-tests", self.root, (0, b"3"))

    def test_zero_matches_preserves_stock_exit_and_diagnostic(self):
        self.write("TMmsgs/enumfile.1", b"")
        self.parity("count-tests", self.root, (1, EMPTY))

    def test_enumeration_work_root_is_literal(self):
        path = self.root / "saved [1]"
        self.write("saved [1]/TMmsgs/enumfile.1", b"")
        self.write("saved 1/TMmsgs/enumfile.1", b"neighbor\n")
        self.parity("count-tests", path, (1, EMPTY))
        self.write("saved [1]/TMmsgs/enumfile.1", b"first\nsecond\n")
        self.parity("count-tests", path, (0, b"2"))

    def test_missing_enumeration_uses_stock_diagnostic(self):
        (self.root / "TMmsgs").mkdir()
        self.parity("count-tests", self.root, (1, EMPTY), needs_fallback=True)


if __name__ == "__main__":
    main()
