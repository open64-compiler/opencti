"""Exercise the Phase 1 bootstrap and intent policy on a real loopback socket."""

from http.client import HTTPConnection
import json
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from cti.api import IntentPolicy, LocalServer, Route
from cti.contracts import REFERENCE_EXPORT, load_reference_export
from cti.serve import load_port, routes

FIXTURE = Path(__file__).resolve().parents[1] / "phase0/reference/evidence/reference-001"


class HTTPHarness:
    def open_server(self, routes, policy=None):
        return self.start_server(LocalServer(0, routes, policy))

    def start_server(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def call(self, server, method, path, headers=None, body=None):
        client = HTTPConnection(*server.server_address, timeout=3)
        try:
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), json.loads(data) if data else None
        finally:
            client.close()


class BootstrapTests(HTTPHarness, unittest.TestCase):
    def test_read_only_health_and_version(self):
        server = self.open_server(routes())
        self.assertEqual(server.server_address[0], "127.0.0.1")
        status, headers, health = self.call(server, "GET", "/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(health, {"version": "v1", "data": {"status": "ok"}})
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.call(server, "HEAD", "/v1/health")[::2], (200, None))
        status, _, version = self.call(server, "GET", "/v1/version")
        self.assertEqual((status, version["data"]["api_version"]), (200, "v1"))
        status, headers, body = self.call(server, "POST", "/v1/health")
        self.assertEqual((status, headers["Allow"], body["error"]["code"]),
                         (405, "GET, HEAD", "method_not_allowed"))
        self.assertEqual(self.call(server, "GET", "/v1/jobs")[0], 404)

    def test_service_command_exits_cleanly(self):
        command = [sys.executable, "-B", "-m", "cti.serve", "--port", "0"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
            try:
                ready, _, _ = select.select([process.stdout], [], [], 5)
                self.assertTrue(ready, "service did not report its listening address")
                address = process.stdout.readline().strip()
                self.assertTrue(address.startswith("OpenCTI listening on http://127.0.0.1:"), address)
                connection = HTTPConnection("127.0.0.1", int(address.rsplit(":", 1)[1]), timeout=3)
                try:
                    connection.request("GET", "/v1/health")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    response.read()
                finally:
                    connection.close()
                process.terminate()
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.kill()

    def test_foreign_host_is_rejected(self):
        server = self.open_server(routes())
        status, _, body = self.call(server, "GET", "/v1/health", {"Host": "foreign.example"})
        self.assertEqual((status, body["error"]["code"]), (400, "invalid_host"))

    def test_external_json_configuration(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "service.json"
            config.write_text('{"port": 0}')
            self.assertEqual(load_port(config), 0)
            for invalid in ('{"port": true}', '{"port": 65536}', '{"host": "0.0.0.0"}'):
                config.write_text(invalid)
                with self.assertRaises(ValueError):
                    load_port(config)


class IntentPolicyTests(HTTPHarness, unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.origin = "http://localhost:8765"
        self.browser = {"Authorization": "Bearer test-browser", "Origin": self.origin,
                        "X-CTI-Intent": "test-intent", "Sec-Fetch-Site": "same-origin"}
        self.client = {"Authorization": "Bearer test-client"}
        policy = IntentPolicy(self.origin, "test-browser", "test-intent", "test-client")
        self.server = self.open_server({"/v1/test-intent": Route(write=self.record)}, policy)

    def record(self):
        self.calls.append("write")
        return {"accepted": True}

    def assert_denied(self, method, headers, status):
        response, _, _ = self.call(self.server, method, "/v1/test-intent", headers)
        self.assertEqual(response, status)
        self.assertEqual(self.calls, [])

    def test_api_01_missing_or_invalid_authentication(self):
        for credentials in ({}, {"Authorization": "Bearer wrong"},
                            {**self.browser, "Authorization": "Bearer wrong"}):
            with self.subTest(credentials=credentials):
                self.assert_denied("POST", credentials, 401)

    def test_api_01_invalid_origin_or_intent(self):
        cases = [
            {**self.browser, "Origin": "https://other.example"},
            {**self.browser, "Origin": "null"},
            {**self.browser, "Sec-Fetch-Site": "cross-site"},
            {"Authorization": self.browser["Authorization"], "X-CTI-Intent": "test-intent"},
            {k: v for k, v in self.browser.items() if k != "Origin"},
            {k: v for k, v in self.browser.items() if k != "X-CTI-Intent"},
            {**self.browser, "X-CTI-Intent": "wrong"},
            {**self.client, "Origin": self.origin},
            {**self.client, "Sec-Fetch-Site": "same-origin"},
        ]
        for credentials in cases:
            with self.subTest(credentials=credentials):
                self.assert_denied("POST", credentials, 403)

    def test_api_03_navigation_and_wrong_methods_cannot_mutate(self):
        for method in ("GET", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE", "TRACE"):
            with self.subTest(method=method):
                self.assert_denied(method, self.browser, 405)
        status, _, _ = self.call(self.server, "GET", "/v1/test-intent?_prefetch=1",
                                 {**self.browser, "Sec-Purpose": "prefetch"})
        self.assertEqual((status, self.calls), (405, []))

    def test_deliberate_browser_and_native_post_are_accepted_by_test_route(self):
        for credentials in (self.browser, self.client):
            status, _, body = self.call(self.server, "POST", "/v1/test-intent", credentials)
            self.assertEqual((status, body["data"]), (200, {"accepted": True}))
        self.assertEqual(self.calls, ["write", "write"])


class FixtureTests(unittest.TestCase):
    def test_loads_retained_reader_export_with_original_totals(self):
        campaigns = load_reference_export(FIXTURE)["campaigns"]
        self.assertEqual([row["view"] for row in campaigns], ["alpha", "beta"])
        for row in campaigns:
            self.assertEqual(row["previous"]["cache"]["STATUS"][1:], [5, "3", 2])
            self.assertEqual(row["current"]["cache"]["STATUS"][1:], [5, "2", 3])

    def test_rejects_modified_reader_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary)
            shutil.copyfile(FIXTURE / "SHA256SUMS.json", evidence / "SHA256SUMS.json")
            export = evidence / REFERENCE_EXPORT
            export.parent.mkdir()
            export.write_text('{"campaigns":[]}')
            with self.assertRaisesRegex(ValueError, "recorded digest"):
                load_reference_export(evidence)


if __name__ == "__main__":
    unittest.main()
