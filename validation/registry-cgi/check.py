"""Compare the native registry with both archived renderers in a disposable deployment."""

import argparse
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cti.registries import registry

PAGES = ("describe-cti-options.cgi", "describe-test-results.cgi")
LAST_CGI = "1ec1e0d0320a37194ef395a0c76064ae468156ed"
BASE = "2b9071863eaa4c92ec01fd582dbd4c95cc0cb69d"


def git_file(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=ROOT)


def cgi(path, cwd, env, *interpreter):
    result = subprocess.run([*interpreter, str(path)], cwd=cwd, env=env, capture_output=True, check=True, text=True)
    headers, body = result.stdout.split("\n\n", 1)
    assert "content-type: text/html" in headers.lower()
    assert "../css/homepages-v5.css" in body
    return headers, body


def rows(body):
    data = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, re.I | re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
        if cells:
            index, *values = [unescape(cell.replace("<b>", "").replace("</b>", "")).strip() for cell in cells]
            assert int(index) == len(data) + 1
            data.append(tuple(values))
    return data


def option_group(body, kind, *, stock=False):
    pattern = (rf"<H1><center>CTI {kind.capitalize()} options</center></H1>.*?<p>\s*(.*?)\s*<p>"
               if stock else rf'<p id="{kind}-options">(.*?)</p>')
    return re.search(pattern, body, re.S)[1].split()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=BASE, help="Git revision with the Perl CGI pages")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="opencti-registry-cgi-") as tmp:
        root = Path(tmp)
        old, new = root / "legacy", root / "python"
        for directory in (old, new):
            for part in ("conf", "lib", "www/cgi-bin"):
                (directory / part).mkdir(parents=True, exist_ok=True)
        (new / "cti").mkdir()
        for name in ("__init__.py", "registries.py"):
            shutil.copy2(ROOT / "cti" / name, new / "cti" / name)
        for part in ("conf", "lib"):
            for source in (ROOT / part).iterdir():
                if source.suffix in {".conf", ".pm", ".env", ".py"}:
                    shutil.copy2(source, new / part / source.name)
                    if source.suffix != ".py":
                        (old / part / source.name).write_bytes(git_file(args.baseline, source.relative_to(ROOT)))
        (new / "lib/cti_registry_cgi.py").write_bytes(git_file(LAST_CGI, "lib/cti_registry_cgi.py"))
        for page in PAGES:
            relative = Path("www/cgi-bin") / page
            (old / relative).write_bytes(git_file(args.baseline, relative))
            (new / relative).write_bytes(git_file(LAST_CGI, relative))
            (new / relative).chmod(0o755)

        common = {key: value for key, value in os.environ.items() if key not in {"CTI_HOME", "DTM_HOME"}}
        stock = [cgi(old / "www/cgi-bin" / name, root, {**common, "CTI_HOME": str(old), "DTM_HOME": ""}, "perl")[1]
                 for name in PAGES]
        options, results = [cgi(new / "www/cgi-bin" / name, root, common)[1] for name in PAGES]
        # Hook descriptions have changed since the historical deployment.
        # Verify historical identifiers, then compare renderers on the same data.
        historical = {key.removeprefix("TestLevelCustomizableOptions.conf:") for key, _ in rows(stock[0])}
        assert historical == {key for key, _ in rows(options)}
        assert {row[0] for row in rows(stock[1])} == {row[0] for row in rows(results)}
        for name in ("TestLevelCustomizableOptions.conf", "TestResultTypes.conf"):
            shutil.copy2(new / "conf" / name, old / "conf" / name)
        current = [cgi(old / "www/cgi-bin" / name, root, {**common, "CTI_HOME": str(old), "DTM_HOME": ""}, "perl")[1]
                   for name in PAGES]
        legacy_options = rows(current[0])
        assert sorted(legacy_options) == rows(options)
        assert sorted((r["key"], r["description"]) for r in registry("options")["entries"]) == rows(options)
        assert ("APP_LANG",) == tuple(key for key, _ in rows(options) if key == "APP_LANG")
        count = {}
        for kind in ("saved", "unsaved"):
            entries = option_group(options, kind)
            assert option_group(stock[0], kind, stock=True) == entries
            count[kind] = len(entries)

        prior_results = rows(current[1])
        labels = [(tag, label.removesuffix("@") if properties == "n/a" else label, properties, description)
                  for tag, label, properties, description in prior_results]
        assert labels == rows(results)
        assert sorted((r["key"], r["label"], r["properties"] or "n/a", r["description"])
                      for r in registry("results")["entries"]) == rows(results)

        alternate = root / "alternate site"
        (alternate / "conf").mkdir(parents=True)
        (alternate / "conf/TestResultTypes.conf").write_text(
            "LegacyTag@Old label@Legacy description\n"
            "ModernTag@New label@@Text <strong> & extra @ sign\n"
            "BadRegistryRow\n", encoding="utf-8")
        (new / "lib/CTI_global.env").write_text('CTI_HOME="${REGISTRY_SITE}"\n', encoding="utf-8")
        page = new / "www/cgi-bin" / PAGES[1]
        site_env = {**common, "REGISTRY_SITE": str(alternate), "QUERY_STRING": f"CTI_HOME={old}"}
        _, site_body = cgi(page, root, site_env)
        assert rows(site_body) == [("LegacyTag", "Old label", "n/a", "Legacy description"),
                                   ("ModernTag", "New label", "n/a", "Text <strong> & extra @ sign")]
        assert "&lt;strong&gt; &amp;" in site_body and "Line 3 could not be parsed." in site_body
        _, override_body = cgi(page, root, {**site_env, "CTI_HOME": str(new)})
        assert rows(override_body) == rows(results)
        headers, missing = cgi(page, root, {**common, "CTI_HOME": str(root / "missing")})
        assert "Status: 500 Internal Server Error" in headers and str(root) not in missing

    print(json.dumps({"perl_baseline": args.baseline, "option_rows": len(legacy_options), "option_groups": count,
                      "result_rows": len(prior_results), "native_registry_parity_and_historical_keys": True,
                      "legacy_trailing_at_labels_corrected": sum(before != after for before, after in zip(prior_results, labels)),
                      "historical_three_column_results": True, "configured_cti_home_and_environment_override": True,
                      "malformed_rows_and_missing_files_reported": True, "request_cannot_select_a_registry_path": True,
                      "markup_escaped": True}, indent=2))


if __name__ == "__main__":
    main()
