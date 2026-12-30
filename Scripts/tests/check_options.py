"""Exercise binary and text snapshots with a real options file."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "saveOpt2Env"


class Options(unittest.TestCase):
    def test_snapshot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            option = root / "case [1].opt"
            target = root / "saved values"
            option.write_bytes(b"export SAMPLE='a b=c\nline two\xff'\nexport BLANK=''\n")
            for flags in (["--null"], ["--null", "/missing/interpreter"]):
                subprocess.run([SCRIPT, *flags, option, target], cwd=root, check=True)
                data = target.read_bytes()
                self.assertTrue(data.endswith(b"\0"))
                self.assertIn(b"SAMPLE=a b=c\nline two\xff", data.split(b"\0"))
                self.assertIn(b"BLANK=", data.split(b"\0"))
            option.write_text("return 13\n")
            result = subprocess.run([SCRIPT, "--null", option, target], cwd=root)
            self.assertEqual(result.returncode, 13)
            self.assertEqual(target.read_bytes(), data)
            option.write_text("export SAMPLE='=test example'\n")
            subprocess.run([SCRIPT, option, target], cwd=root, check=True)
            self.assertIn(b"SAMPLE==test example", target.read_bytes().splitlines())


if __name__ == "__main__":
    unittest.main()
