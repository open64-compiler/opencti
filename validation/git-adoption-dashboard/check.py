"""Qualify browser enrollment against a disposable Git checkout and results store."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import runpy
from secrets import token_urlsafe
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cti.adoption import Adoption, git
from cti.serve import make_server
from cti.snapshots import Entry
from cti.store import Store, atomic_write, canonical

DEMO = runpy.run_path(str(ROOT / "tools/add-test-demo"))


def main():
    with TemporaryDirectory(prefix="opencti-adoption-browser-") as directory:
        scratch = Path(directory).resolve()
        demo, _, _ = DEMO["create_demo"](scratch / "demo")
        config, state = scratch / "config.json", scratch / "adoption"
        atomic_write(config, canonical({"checkout": str(demo.checkout), "drafts": str(demo.drafts),
                                        "state": str(state), "client_token": token_urlsafe(32)}), mode=0o600)
        store = Store.create(scratch / "store")
        original_head = (store.root / "head.json").read_bytes()
        with make_server(0, store.root) as disabled:
            assert "/test-adoption" not in disabled.routes
        with make_server(0, store.root, adoption_config=config) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection(*server.server_address)
                try:
                    conn.request("POST", "/v1/adoption-plans", "{\"draft\":\"hello\"}",
                                 {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    assert response.status == 401
                    response.read()
                finally:
                    conn.close()
                env = os.environ.copy()
                chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                if chrome.is_file():
                    env.setdefault("CTI_CHROME_PATH", str(chrome))
                origin = f"http://127.0.0.1:{server.server_address[1]}"
                result = subprocess.run(["node", str(HERE / "browser.cjs"), origin, str(state), str(demo.checkout)],
                                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=65)
                assert result.returncode == 0, result.stdout + result.stderr
            finally:
                server.shutdown()
                thread.join()

        browser = json.loads(result.stdout)
        plan = browser.pop("plan")
        service = Adoption(demo.checkout, state, demo.drafts)
        _, _, stage, ready = service.paths(plan)
        assert service.review(plan)["state"] == "aborted" and not ready.exists()
        paths = {str(path.relative_to(stage)): path.read_bytes()
                 for path in (stage / "cti_groups").rglob("*") if path.is_file()}
        staged = {"groups/" + name.removeprefix("cti_groups/"): Entry(0o644, raw) for name, raw in paths.items()}
        assert set(DEMO["discover"](staged)) == {DEMO["EXISTING_TEST"], DEMO["ENROLLED_TEST"]}
        assert paths[DEMO["EXISTING_MASTER"]] == DEMO["BASE_FILES"][DEMO["EXISTING_MASTER"]]
        assert git(demo.checkout, "status", "--porcelain") == b""
        assert (store.root / "head.json").read_bytes() == original_head
        print(json.dumps({**browser, "enabled_only_for_configured_checkout": True, "authorization_required": True,
                          "parent_group_discovered_staged_test": True, "base_checkout_unchanged": True,
                          "existing_baseline_unchanged": True, "results_head_unchanged": True,
                          "withdrawal_preserved_staged_files": True}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
