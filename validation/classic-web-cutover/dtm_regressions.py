"""Check the dedicated pilot cutover with no access to a live Classic scheduler."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from cti.serve import make_server
from cti.store import Store
from cti import dtm_pilot as pilot

SETTING = "OPENCTI_DTM_PILOT_URL"
TARGET = "http://127.0.0.1:8010/dtm-pilot"
PHP = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--cap-drop", "ALL", "-i"]


def status_page(site, target):
    # Request the actual PHP bookmark via HTTP. The container has only
    # loopback, no dTM XML configuration and no scheduler.
    command = [*PHP, "-v", f"{site}:/site:ro", "-w", "/site", "-e", f"{SETTING}={target}",
               "php:8.3-cli-alpine", "sh", "-ec", "php -S 127.0.0.1:8020 >/dev/null 2>&1 & php"]
    probe = r"""<?php
for ($i = 0; $i < 100; ++$i) {
    if ($ready = @fsockopen("127.0.0.1", 8020)) { fclose($ready); break; }
    usleep(20000);
}
foreach (["GET", "HEAD", "POST"] as $method) {
    $context = stream_context_create(["http" => [
        "follow_location" => 0, "ignore_errors" => true, "method" => $method
    ]]);
    file_get_contents("http://127.0.0.1:8020/dTMState.php?server=remote&dumpUser=bob&cancel=42:1",
                      false, $context);
    echo implode("\n", $http_response_header) . "\n\n";
}
"""
    raw = subprocess.check_output(command, input=probe, text=True, timeout=20)
    return raw.strip().split("\n\n")


class DtmCutover(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.site = self.root / "site"
        shutil.copytree(ROOT / "dtm/www/cgi-bin", self.site)

    def test_bookmark_selects_only_the_confirmed_pilot_ticket(self):
        spool = self.root / "spool"
        spool.mkdir(mode=0o700)
        first, peer = "a" * 32, "b" * 32
        for ticket, group in ((first, "41"), (peer, "42")):
            work = pilot.workspace(spool, ticket)
            work.mkdir(mode=0o700)
            pilot.save(work / "request.json", {
                "schema": "opencti.dtm-pilot-request/v1", "ticket": ticket, "variant": "pass",
                "task": f"{group}:1:{pilot.UNIT}", "group": group, "state": "queued",
            })
        received = []

        @contextmanager
        def scheduler(port):
            # Stand in for Java only at the wire boundary.
            from io import BytesIO

            class Stream(BytesIO):
                def write(self, data):
                    received.append((port, data))
                    return len(data)

            yield Stream(b"KILLED%41%1%pending\n")

        store = Store.create(self.root / "store")
        with patch("cti.dtm_dashboard.platform.system", return_value="Linux"):
            server = make_server(0, store.root, dtm_pilot_spool=spool, dtm_pilot_port=6969)
        self.addCleanup(server.server_close)
        target = f"http://127.0.0.1:{server.server_address[1]}/dtm-pilot"
        get, head, post = status_page(self.site, target)
        for response in (get, head):
            self.assertIn(" 303 ", response)
            self.assertIn("Referrer-Policy: no-referrer", response)
            self.assertIn("Cache-Control: no-store", response)
            location, = [line[10:] for line in response.splitlines() if line.startswith("Location: ")]
            self.assertEqual(location, target)
        self.assertIn(" 409 ", post)
        self.assertNotIn("Location:", post)
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        chrome = os.environ.get("CTI_CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        with patch("cti.dtm_pilot.scheduler", scheduler):
            subprocess.run(["node", HERE / "dtm.cjs", location, first, peer], check=True, timeout=45,
                           cwd=ROOT, env={**os.environ, "CTI_CHROME_PATH": chrome})
        self.assertEqual(received, [(6969, f"KILL%{pilot.USER}%41%1%{pilot.workspace(spool, first)}\n".encode())])
        self.assertEqual(pilot.status(pilot.workspace(spool, first))["state"], "cancel_requested")
        self.assertEqual(pilot.status(pilot.workspace(spool, peer))["state"], "queued")

    def test_invalid_target_never_reopens_classic(self):
        for target in ("", TARGET + "?cancel=41", TARGET.replace("8010", "65536"), "https://remote/dtm-pilot"):
            for response in status_page(self.site, target):
                self.assertIn(" 503 ", response)
                self.assertNotIn("Location:", response)

    def test_saved_controls_cannot_execute(self):
        home = self.root / "dtm"
        (home / "bin").mkdir(parents=True)
        (home / "log").mkdir()
        command = home / "bin/dtm"
        command.write_text("#!/bin/sh\necho called >> unexpected\n")
        command.chmod(0o700)
        for target in (TARGET, "", "bogus"):
            for fields in (dict(user="bob", cancel="42:1"), dict(user="bob", cancel="bob"),
                           dict(host="node", switch="enable"), dict(mach="node", person="bob", info="disable")):
                body = urlencode(dict(dtmhome=home, server="localhost", dtmhost="localhost", **fields))
                post = "mach" in fields
                env = dict(PATH=os.environ["PATH"], OPENCTI_DTM_PILOT_URL=target,
                           REQUEST_METHOD="POST" if post else "GET", QUERY_STRING="" if post else body,
                           CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/x-www-form-urlencoded")
                reply = subprocess.check_output([sys.executable, self.site / "dtmcmd.cgi"], cwd=self.root, env=env,
                                                input=body if post else "", text=True, timeout=5)
                self.assertTrue(reply.startswith("Status: 410"))
                self.assertNotIn("Location:", reply)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertFalse(list((home / "log").iterdir()))

    def test_classic_pool_controls_remain_for_unmigrated_deployments(self):
        # Exercise the PHP renderer in isolation, just as readers.py checks the log links.
        source = (self.site / "dTMState.php").read_text()
        render = source[source.index("function machinePoolSummary("):source.index("function userTaskTable(")]
        probe = """<?php
$refswitch = "a href=./dtmcmd.cgi?phps=dTMState.php&dtmhome=/scheduler";
machinePoolSummary([1, "Default", 2,
    "worker1:Linux:Linux:x:y:1:1:1:1:0:/work:test:true:true:",
    "worker2:Linux:Linux:x:y:1:1:1:1:0:/work:test:true:false:maintenance"]);
"""
        out = subprocess.check_output([*PHP, "php:8.3-cli-alpine", "php"],
                                      input=probe + render, text=True, timeout=20)
        self.assertIn("host=worker1&switch=disable", out)
        self.assertIn("host=worker2&switch=enable", out)
        self.assertIn("maintenance", out)


if __name__ == "__main__":
    unittest.main()
