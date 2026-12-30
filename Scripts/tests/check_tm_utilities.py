"""Exercise the Test Manager's two migrated file helpers with byte-exact fixtures."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from check_diff_compare import ENV, ROOT, invoke

SCRIPT = ROOT / "Scripts" / "tmUtilities.py"


class TestUtilities(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="opencti-tm-utilities-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def check(self, operation, value, expected):
        result = invoke([sys.executable, "-B", str(SCRIPT), operation, str(value)], self.root, ENV)
        self.assertEqual(result[:2], expected, result[2])

    def test_skip_list_preserves_order_whitespace_and_bytes(self):
        path = self.write("skip list", b"# header\n \t\n  # another\nGroup/Case  \nentry-\xff\r\nlast")
        expected = b"Group/Case   entry-\xff\r last"
        self.check("single-line", path, (0, expected))

    def test_empty_skip_list_and_missing_file(self):
        self.check("single-line", self.write("skip", b" \t\n# comment\n"), (0, b""))
        self.check("single-line", self.root / "missing", (1, b""))

    def test_one_unit_counts_newlines_not_records_without_terminator(self):
        self.write("TMmsgs/enumfile.1", b"case/first\ncase/unterminated")
        self.check("count-tests", self.root, (0, b"1"))

    def test_multiple_units_total_and_ignore_other_artifacts(self):
        self.write("TMmsgs/enumfile.1", b"first\nsecond\n")
        self.write("TMmsgs/enumfile.2", b"third\n")
        self.write("TMmsgs/result.2", b"not a test\n")
        self.check("count-tests", self.root, (0, b"3"))

    def test_empty_file_counts_zero(self):
        self.write("TMmsgs/enumfile.1", b"")
        self.check("count-tests", self.root, (0, b"0"))

    def test_enumeration_work_root_is_literal(self):
        path = self.root / "saved [1]"
        self.write("saved [1]/TMmsgs/enumfile.1", b"")
        self.write("saved 1/TMmsgs/enumfile.1", b"neighbor\n")
        self.check("count-tests", path, (0, b"0"))
        self.write("saved [1]/TMmsgs/enumfile.1", b"first\nsecond\n")
        self.check("count-tests", path, (0, b"2"))

    def test_missing_enumeration_fails(self):
        (self.root / "TMmsgs").mkdir()
        self.check("count-tests", self.root, (1, b""))


if __name__ == "__main__":
    main()
