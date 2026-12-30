"""Configure a disposable Classic tree with a real JDK and no interpreter prompt."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from configure import TEMPLATES


def check():
    java = Path(shutil.which("java")).resolve().parents[1]
    with TemporaryDirectory(prefix="cti-config-") as folder:
        home = Path(folder)
        site = home / "site"
        for name in TEMPLATES:
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        shutil.copy2(ROOT / "configure.py", site)
        shutil.copytree(ROOT / "cti", site / "cti", ignore=shutil.ignore_patterns("__pycache__"))
        env = dict(os.environ, HOME=str(home), JAVA_HOME=str(java), PYTHONPATH="")
        answers = [str(site), "ctiadmin", "localhost", "7131", "7132", str(java),
                   "-Xmx768m", "5010", "/usr/bin/ssh", "localhost", "www", "opencti"]
        for iteration in range(2):
            result = subprocess.run([sys.executable, "-B", "configure.py"], cwd=site, env=env,
                                    input="\n".join(answers) + "\n", capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert "perl" not in result.stdout.lower()
            files = {name: (site / name).read_bytes() for name in TEMPLATES}
            if iteration:
                assert files == previous
            previous = files
        assert str(site).encode() in files["lib/CTI_global.env"]
        assert all(value in files["dtm/conf/dTM_conf.xml"] for value in [b"7131", b"7132", b"localhost"])
        print("Classic configuration and second installation pass matched")


if __name__ == "__main__":
    check()
