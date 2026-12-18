"""Run the actual two Classic URL producers in a disposable workspace."""

from html import unescape
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import parse_qs, urlsplit

from cti.classic_links import producer_urls

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://dashboard.example.test"
UNIT = "Regression/Example"


def check(root, log, rerun):
    original = root / "build + & symbols"
    original.mkdir()
    (original / "docVarGdbTest.err").write_text("... statistics:\nfixture statistics\n")
    (original / "report").write_text("independent build report\n")
    output = root / "hook.txt"
    env = {**os.environ, "CTI_HOME": str(ROOT), "CTI_WEBHOME": "https://classic.example.test",
           "TEST_WORK_DIR": str(original), "CTI_START_TIME": "1", "LOG": str(log), "DTM_HOME": ""}
    for key in ("OPENCTI_NATIVE_URL", "OPENCTI_SCHEDULE"):
        env.pop(key, None)

    def links():
        subprocess.run(["perl", ROOT / "Scripts/utils/docVarTestPostRunHook.pl", UNIT, original, output],
                       cwd=root, env=env, check=True, capture_output=True)
        return [unescape(url) for url in re.findall(r'href="([^"]+)"', output.read_text())]

    fallback = links()
    assert len(fallback) == 2
    for url, filename in zip(fallback, ("docVarGdbTest.err", "report")):
        assert urlsplit(url).path == "/cgi-bin/get-file.cgi"
        assert parse_qs(urlsplit(url).query)["file"] == [str(original / filename)]
    env.update(OPENCTI_NATIVE_URL=BASE, OPENCTI_SCHEDULE="demo")
    generated = links()
    assert generated == producer_urls(BASE, "demo", "build", UNIT)
    for path in (log, rerun):
        env.update(LOG=str(path), USER_OPTIONS_FILE=str(path.with_suffix(".opt")))
        subprocess.run(["perl", "-I" + str(ROOT / "Scripts/drivers/lib"), "-MrecordTestResult", "-e", "generateLogHeader()"],
                       cwd=root, env=env, check=True, stdout=subprocess.DEVNULL)
        header = (original / "log.header").read_text()
        summary, = producer_urls(BASE, "demo", "log", str(path))
        assert "# " + summary + "\n" in header and "/cgi-bin/" not in header
        generated.append(summary)
        if path == rerun:
            rerun.write_text(header + "rerun output\n")
    assert not any(str(root) in link for link in generated)
    staged = root / "cases/relocated"
    original.rename(staged)
    return f"demo={UNIT}={staged}", [url.removeprefix(BASE) for url in generated]
