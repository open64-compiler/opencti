"""Start the local OpenCTI service."""

import argparse
from http import HTTPStatus
import json
from pathlib import Path
import signal
from secrets import token_urlsafe
from threading import Lock

from .adoption import load_config as load_adoption_config
from .api import API_VERSION, APIError, IntentPolicy, LocalServer, Payload, Route
from .catalog import Catalog
from .docker_jobs import DockerJobs, load_docker_config
from .session_bindings import SessionBindings
from .store import Store, StoreError, read_file

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8765


def load_port(path):
    if path is None:
        return DEFAULT_PORT
    path = path.resolve(strict=True)
    # Do not use repository-relative state or store deployment settings in the checkout.
    if path == ROOT or ROOT in path.parents:
        raise ValueError("configuration must be outside the source checkout")
    values = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(values, dict) or values.keys() - {"port"}:
        raise ValueError("configuration must be an object with an optional port")
    return valid_port(values.get("port", DEFAULT_PORT))


def valid_port(value):
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError("port must be an integer from 0 to 65535")
    return value


def routes():
    return {
        "/v1/health": Route(read=lambda: {"status": "ok"}),
        "/v1/version": Route(read=lambda: {"service": "opencti", "api_version": API_VERSION}),
    }


def dashboard_page(policy):
    content = (ROOT / "web/dashboard.html").read_text(encoding="utf-8")
    if policy:
        meta = (f'<meta name="cti-browser-token" content="{policy.browser_token}">'
                f'<meta name="cti-browser-intent" content="{policy.browser_intent}">')
        content = content.replace("<!-- intent -->", meta)
    return Payload(content.encode(), "text/html; charset=utf-8", headers=(
        ("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"),
        ("Referrer-Policy", "no-referrer"),
    ))


def make_server(port, state_dir=None, session_config=None, docker_config=None, adoption_config=None):
    static = routes()
    if state_dir is None:
        if session_config is not None:
            raise ValueError("session bindings require a retained results store")
        if docker_config is not None:
            raise ValueError("Docker execution requires a retained results store")
        if adoption_config is not None:
            raise ValueError("Adoption requires a retained results store")
        return LocalServer(port, static)
    root = state_dir.resolve()
    if root == ROOT or ROOT in root.parents:
        raise ValueError("store state must be outside the checkout")
    sessions = None
    if session_config is not None:
        config = session_config.resolve(strict=True)
        if ROOT in config.parents:
            raise ValueError("session configuration must be outside the checkout")
        sessions = SessionBindings(config)
    docker = client_token = source = approvals = None
    if docker_config is not None:
        path = docker_config.absolute()
        if path.resolve() == ROOT or ROOT in path.resolve().parents:
            raise ValueError("Docker configuration must be outside the checkout")
        docker, client_token, source, approvals = load_docker_config(path)
    adoption = None
    if adoption_config is not None:
        path = adoption_config.absolute()
        if ROOT == path.resolve() or ROOT in path.resolve().parents:
            raise ValueError("Adoption configuration must be outside the checkout")
        adoption, adoption_token = load_adoption_config(path)
        if client_token is not None and adoption_token != client_token:
            raise ValueError("Enabled Docker and adoption routes must use the same local client token")
        client_token = adoption_token
    jobs = None
    # The journal head is atomically published. Each HTTP request uses one catalog
    # snapshot and rebuilds only after a new commit or checkpoint.
    head_path = root / "head.json"
    head = read_file(head_path)
    session_state = root / "debug-sessions" if docker is not None else None
    catalog = Catalog(Store(root), sessions, session_state)
    catalog_lock = Lock()

    def resolve(path, query, headers):
        nonlocal head, catalog
        for service in (jobs, adoption):
            route = service.resolve(path) if service is not None else None
            if route is not None:
                return route
        with catalog_lock:
            try:
                current = read_file(head_path)
                if current != head:
                    catalog = Catalog(Store(root), sessions, session_state)
                    head = current
            except StoreError as exc:
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_unavailable",
                               "The committed results could not be verified") from exc
            snapshot = catalog
        return snapshot.resolve(path, query, headers)
    static.update({
        "/dashboard.css": Route(read=lambda: Payload((ROOT / "web/dashboard.css").read_bytes(), "text/css")),
        "/dashboard.js": Route(read=lambda: Payload((ROOT / "web/dashboard.js").read_bytes(), "text/javascript")),
    })
    server = LocalServer(port, static, resolver=resolve)
    try:
        if docker is not None:
            jobs = DockerJobs(Store(root), docker, source, approvals)
            server.on_close = jobs.close
        if sessions is not None or jobs is not None or adoption is not None:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            server.intent_policy = IntentPolicy(origin, token_urlsafe(32), token_urlsafe(32),
                                                client_token or token_urlsafe(32))
    except (OSError, ValueError):
        server.server_close()
        raise
    server.routes["/"] = Route(read=lambda: dashboard_page(server.intent_policy))
    return server


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="external JSON configuration file")
    parser.add_argument("--port", type=int, help="local loopback port (0 assigns a free port)")
    parser.add_argument("--state-dir", type=Path, help="private store created by cti.ingest")
    parser.add_argument("--session-bindings", type=Path, help="optional external Terminal registration map")
    parser.add_argument("--docker-config", type=Path, help="optional private local Docker worker configuration")
    parser.add_argument("--adoption-config", type=Path, help="optional private Git adoption configuration")
    args = parser.parse_args()
    try:
        port = load_port(args.config)
        if args.port is not None:
            port = valid_port(args.port)
        server = make_server(port, args.state_dir, args.session_bindings, args.docker_config, args.adoption_config)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    signal.signal(signal.SIGTERM, interrupt)
    with server:
        print(f"OpenCTI listening on http://127.0.0.1:{server.server_address[1]}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
