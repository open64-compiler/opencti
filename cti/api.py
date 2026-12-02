"""HTTP route and intent policy for the local OpenCTI API."""

from dataclasses import dataclass
from hmac import compare_digest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Callable, Mapping, Optional

API_VERSION = "v1"


@dataclass(frozen=True)
class Payload:
    data: bytes
    content_type: str
    status: int = HTTPStatus.OK
    headers: tuple = ()


class APIError(ValueError):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Route:
    read: Optional[Callable[[], dict]] = None
    write: Optional[Callable[[], dict]] = None

    @property
    def methods(self):
        reads = ("GET", "HEAD") if self.read else ()
        return reads + (("POST",) if self.write else ())


def header(headers, name):
    values = headers.get_all(name, [])
    if len(values) > 1:
        raise APIError(HTTPStatus.BAD_REQUEST, "duplicate_header", f"Expected at most one {name} header")
    return values[0] if values else None


def equal(value, secret):
    return bool(value and secret and compare_digest(value.encode(), secret.encode()))


@dataclass(frozen=True, repr=False)
class IntentPolicy:
    """Separate browser credentials from explicitly authorized non-browser clients."""

    origin: str
    browser_token: str
    browser_intent: str
    client_token: str

    def __post_init__(self):
        secrets = {self.browser_token, self.browser_intent, self.client_token}
        if "" in secrets or len(secrets) != 3:
            raise ValueError("browser authorization, browser intent, and client credentials must differ")

    def authorize(self, headers):
        authorization = header(headers, "Authorization")
        origin = header(headers, "Origin")
        intent = header(headers, "X-CTI-Intent")
        fetch_site = header(headers, "Sec-Fetch-Site")
        browser_context = origin is not None or any(
            name.lower().startswith("sec-fetch-") for name in headers
        )

        if equal(authorization, "Bearer " + self.client_token):
            if not browser_context:
                return
            raise APIError(HTTPStatus.FORBIDDEN, "invalid_client_context",
                           "Non-browser credentials require a non-browser request")
        if not equal(authorization, "Bearer " + self.browser_token):
            raise APIError(HTTPStatus.UNAUTHORIZED, "unauthorized", "Valid authorization is required")
        if origin != self.origin or fetch_site not in (None, "same-origin"):
            raise APIError(HTTPStatus.FORBIDDEN, "invalid_origin", "The browser origin must match the local service")
        if not equal(intent, self.browser_intent):
            raise APIError(HTTPStatus.FORBIDDEN, "invalid_intent", "Valid browser intent is required")


class LocalHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, format, *args):
        # The standard handler includes the request target in its default logs.
        # Keep request targets, credentials, and private state out of service logs.
        pass

    def send_json(self, status, value, allow=()):
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
        extra = (("Allow", ", ".join(allow)),) if allow else ()
        self.send_payload(Payload(raw, "application/json", status, extra))

    def send_payload(self, payload):
        self.send_response(payload.status)
        self.send_header("Content-Type", payload.content_type)
        self.send_header("Content-Length", str(len(payload.data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in payload.headers:
            self.send_header(name, value)
        if payload.status == HTTPStatus.UNAUTHORIZED:
            self.send_header("WWW-Authenticate", 'Bearer realm="OpenCTI"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload.data)

    def problem(self, status, code, message, allow=()):
        self.send_json(status, {"version": API_VERSION, "error": {"code": code, "message": message}}, allow)

    def send_error(self, code, message=None, explain=None):
        # Parser failures must also use the API error envelope.
        self.close_connection = True
        self.problem(code, "invalid_http_request", HTTPStatus(code).phrase)

    def dispatch(self):
        try:
            if header(self.headers, "Host") not in self.server.local_hosts:
                raise APIError(HTTPStatus.BAD_REQUEST, "invalid_host", "Use the local service address")
            path, _, query = self.path.partition("?")
            route = self.server.routes.get(path)
            if route is None and self.server.resolver:
                route = self.server.resolver(path, query, self.headers)
            if route is None:
                raise APIError(HTTPStatus.NOT_FOUND, "not_found", "No route matches this path")
            if self.command not in route.methods:
                self.problem(HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
                             "This method is unavailable for the route", route.methods)
                return

            if self.command == "POST":
                if self.server.intent_policy is None:
                    raise APIError(HTTPStatus.FORBIDDEN, "writes_disabled", "Mutation policy is unavailable")
                self.server.intent_policy.authorize(self.headers)
                data = route.write()
            else:
                data = route.read()
            if isinstance(data, Payload):
                self.send_payload(data)
            else:
                self.send_json(HTTPStatus.OK, {"version": API_VERSION, "data": data})
        except APIError as error:
            self.problem(error.status, error.code, str(error))

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = dispatch


class LocalServer(ThreadingHTTPServer):
    """Bind to IPv4 loopback and serve the declared routes."""

    def __init__(self, port: int, routes: Mapping[str, Route], intent_policy: Optional[IntentPolicy] = None, resolver=None):
        super().__init__(("127.0.0.1", port), LocalHandler)
        self.routes = dict(routes)
        self.intent_policy = intent_policy
        self.resolver = resolver
        selected_port = self.server_address[1]
        self.local_hosts = {f"127.0.0.1:{selected_port}", f"localhost:{selected_port}"}
