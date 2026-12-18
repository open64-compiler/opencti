"""Start the local OpenCTI service."""

import argparse
from dataclasses import replace
from html import escape
from http import HTTPStatus
import json
from pathlib import Path
import re
import signal
from secrets import token_urlsafe
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlsplit

from .adoption import MAX_PLAN, load_config as load_adoption_config
from .api import API_VERSION, APIError, IntentPolicy, LocalServer, Payload, Route
from .catalog import Catalog
from .classic_annotations import ClassicAnnotations
from .classic_details import ClassicDetails, ClassicReruns
from .classic_failures import ClassicFailures
from .classic_files import ClassicFiles
from .classic_launch import ClassicLaunch, PREFIX as CLASSIC_PRESET_PREFIX
from .classic_start import ClassicStart
from .classic_promotion import ClassicPromotion
from .classic_refresh import ClassicRefresh
from .classic_schedules import ClassicSchedules
from .compiler_baselines import CompilerBaselines, Credential, render_report, report, safe_action
from .config import load_config, valid_port
from .distribution import NATIVE_RELEASE
from .dtm_dashboard import DtmDashboard
from .dtm_provider import DtmQueue, TARGET as DTM
from .execution_providers import ProviderRoutes, SshProvider, WebQueueProvider
from .launch_h20 import H20Launch
from .overview import query_options, render as render_overview
from .registries import registry, render_registry
from .remote_gpu import RemoteGpu
from .retention import Retention
from .riscv_jobs import RiscvJobs
from .run_matrix import matrix_query, render_activity, render_matrix
from .session_bindings import SessionBindings
from .store import Store, StoreError, read_file
from .test_launcher import DEFAULT_PRESET, TestLauncher

ROOT = Path(__file__).resolve().parents[1]
LAUNCH_LINK = '<a class="nav-link" href="/launch">Submit tests</a>'
START_LINK = '<a class="nav-link" href="/classic-start">Start tests</a>'
CLASSIC_SCHEDULE_LINK = '<a class="nav-link" href="/classic-schedule">Classic schedules</a>'


def load_port(path):
    return load_config(path)[0]


def routes():
    return {
        "/v1/health": Route(read=lambda: {"status": "ok"}),
        "/v1/version": Route(read=lambda: {"service": "opencti", "api_version": API_VERSION}),
    }


def html_page(content):
    return Payload(content.encode(), "text/html; charset=utf-8", headers=(
        ("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"),
        ("Referrer-Policy", "no-referrer"),
    ))


def legacy_dashboard_url(value):
    if value is None:
        return None
    if not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError("Legacy dashboard URL must be an absolute HTTP(S) base URL")
    parts = urlsplit(value)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("Legacy dashboard URL must have no credentials, query or fragment")
    parts.port  # Reject an invalid or out-of-range port.
    return value


def dashboard_page(policy, enable_annotations=False, enable_launcher=False, legacy_url=None, classic_schedules=False,
                   add_tests=""):
    content = (ROOT / "web/dashboard.html").read_text(encoding="utf-8")
    if policy:
        meta = (f'<meta name="cti-browser-token" content="{policy.browser_token}">'
                f'<meta name="cti-browser-intent" content="{policy.browser_intent}">')
        content = content.replace("<!-- intent -->", meta)
    if enable_annotations:
        content = content.replace("<!-- features -->", '<meta name="cti-failure-annotations" content="enabled">')
    if enable_launcher:
        content = content.replace("<!-- launcher -->", LAUNCH_LINK + START_LINK + add_tests)
    if classic_schedules:
        content = content.replace("<!-- classic-schedules -->", CLASSIC_SCHEDULE_LINK)
    if legacy_url:
        content = content.replace('<!-- legacy-dashboard -->Legacy dashboard actions are unavailable in this local view.',
                                  f'<a href="{escape(legacy_url, quote=True)}" target="_blank" rel="noopener noreferrer">'
                                  'Open configured legacy dashboard</a>. Site login and availability apply.')
    return html_page(content)


def browser_page(name, policy, replacements=()):
    content = (ROOT / "web" / name).read_text(encoding="utf-8")
    meta = ""
    if policy:
        meta = (f'<meta name="cti-browser-token" content="{policy.browser_token}">'
                f'<meta name="cti-browser-intent" content="{policy.browser_intent}">')
    for marker, value in replacements:
        content = content.replace(marker, value)
    return html_page(content.replace("<!-- intent -->", meta))


def registries_page(data):
    template = (ROOT / "web/registries.html").read_text(encoding="utf-8")
    return html_page(template.replace("<!-- registries -->", render_registry("options", data["options"]) + render_registry("results", data["results"])))


def store_root(path):
    root = path.resolve()
    if root == ROOT or ROOT in root.parents:
        raise ValueError("store state must be outside the checkout")
    return root


def snapshot_loader(root, sessions=None, session_state=None, enable_annotations=False, open_replay_in_terminal=False):
    store = Store(root)
    head_path = root / "head.json"
    head = catalog = None
    lock = Lock()

    def load():
        nonlocal head, catalog
        with lock:
            try:
                current = read_file(head_path)
                if current != head or catalog is None or catalog.unavailable_objects:
                    try:
                        catalog = Catalog(store, sessions, session_state, enable_annotations, open_replay_in_terminal)
                    except StoreError:
                        records, unavailable = store.inspection_records()
                        if not unavailable:
                            raise
                        catalog = Catalog(store, records=records, unavailable_objects=unavailable)
                    head = current
            except (OSError, StoreError) as exc:
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_unavailable",
                               "The committed results could not be verified") from exc
            return catalog

    load.store = store
    return load


def protect_write(route, store):
    if route is None or route.write is None:
        return route

    def write(*args):
        try:
            store.records()
        except (OSError, StoreError) as exc:
            raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_read_only",
                           "Restore the unavailable evidence before modifying this results store.") from exc
        return route.write(*args)

    return replace(route, write=write)


def make_server(port, state_dir=None, session_config=None, docker_config=None, adoption_config=None,
                overview_sources=(), state_label="Current store", enable_annotations=False,
                enable_replay=False, open_replay_in_terminal=False, enable_launcher=False, compiler_labels=(),
                launch_presets=(), h20_launch_config=None, demo_launch_state=None, legacy_url=None, riscv_worker_config=None,
                classic_schedules=(), classic_failures=(), classic_failure_links=None, enable_classic_annotations=False,
                classic_details=(), classic_artifact_roots=(), classic_launch=(),
                dtm_pilot_spool=None, dtm_pilot_port=None, classic_rerun=(), enable_classic_promotion=False,
                dtm_provider_root=None, baseline_maintainer_credentials=None, baseline_admin_credentials=None,
                classic_triage_logs=(), classic_builds=(), classic_option_vars=(), classic_link_origin=None,
                classic_registry_dir=None, classic_files=(), classic_refresh=(), classic_start_config=None, dtm_pool_root=None):
    managed = None
    if dtm_pool_root is not None and state_dir is None:
        raise ValueError("Managed dTM requires --state-dir")
    static = routes()
    if (dtm_pilot_spool is None) != (dtm_pilot_port is None):
        raise ValueError("Configure both --dtm-pilot-spool and --dtm-pilot-port")
    dtm = DtmDashboard(dtm_pilot_spool, dtm_pilot_port, ROOT) if dtm_pilot_spool is not None else None
    legacy_url = legacy_dashboard_url(legacy_url)
    schedules = ClassicSchedules(classic_schedules, ROOT, legacy_url)
    registries = {key: registry(key, conf=classic_registry_dir) for key in ("options", "results")}
    failures = ClassicFailures(classic_failures, classic_failure_links, schedules, ROOT,
                               legacy_dashboard_url(classic_link_origin))
    details = ClassicDetails(classic_details, failures, ROOT) if classic_details else None
    failures.details = details
    if classic_artifact_roots and not schedules.schedules:
        raise ValueError("Classic artifact roots require a registered Classic schedule")
    if classic_triage_logs and not classic_artifact_roots:
        raise ValueError("Register a --classic-artifact-root for triage logs")
    if (classic_builds or classic_option_vars or classic_files) and not classic_artifact_roots:
        raise ValueError("Register a --classic-artifact-root for files and option includes")
    files = ClassicFiles(classic_artifact_roots, schedules, failures, classic_triage_logs,
                         classic_builds, classic_option_vars, classic_files) if classic_artifact_roots else None
    failures.files = files
    if classic_refresh and not state_dir:
        raise ValueError("Classic refresh requires --state-dir")
    launch_enabled = enable_launcher or demo_launch_state is not None
    if dtm_provider_root is not None and (not enable_launcher or state_dir is None):
        raise ValueError("The Java dTM provider requires --enable-launcher and --state-dir")
    if enable_launcher and demo_launch_state is not None:
        raise ValueError("Choose live submission or demo submission for this dashboard.")
    if open_replay_in_terminal and not enable_replay:
        raise ValueError("Opening replay in Terminal requires --enable-replay")
    if (launch_presets or h20_launch_config or classic_launch or classic_start_config) and not enable_launcher:
        raise ValueError("Launch configuration requires --enable-launcher")
    if classic_rerun and (details is None or not enable_launcher):
        raise ValueError("Classic rerun bindings require --classic-details and --enable-launcher")
    if enable_classic_promotion and (not classic_rerun or adoption_config is None):
        raise ValueError("Classic baseline promotion requires --classic-rerun and --adoption-config")
    if state_dir is None:
        if dtm:
            raise ValueError("The dTM pilot dashboard requires --state-dir")
        if schedules.schedules:
            raise ValueError("Classic schedules require --state-dir")
        if legacy_url is not None:
            raise ValueError("Legacy dashboard links require --state-dir")
        if session_config is not None:
            raise ValueError("session bindings require a retained results store")
        if docker_config is not None:
            raise ValueError("Docker execution requires a retained results store")
        if adoption_config is not None:
            raise ValueError("Adoption requires a retained results store")
        if overview_sources:
            raise ValueError("Additional overview sources require --state-dir")
        if enable_annotations:
            raise ValueError("Failure annotations require --state-dir")
        if enable_replay:
            raise ValueError("Replay sessions require --state-dir")
        if launch_enabled:
            raise ValueError("Test launching requires --state-dir")
        return LocalServer(port, static)
    catalog_only = not launch_enabled
    launch_enabled = True
    if riscv_worker_config is not None and catalog_only:
        raise ValueError('RISC-V execution configuration requires --enable-launcher or demo mode')
    root = store_root(state_dir)
    dtm_queue = None
    if dtm_provider_root is not None:
        spool = store_root(dtm_provider_root)
        if spool == root or root in spool.parents or spool in root.parents:
            raise ValueError("Keep the Java dTM scheduler spool separate from the results store")
        dtm_queue = DtmQueue(Store(root), spool)
    if classic_rerun:
        details.reruns = ClassicReruns(classic_rerun, details.paths, Store(root))
    sessions = None
    if session_config is not None:
        config = session_config.resolve(strict=True)
        if ROOT in config.parents:
            raise ValueError("session configuration must be outside the checkout")
        sessions = SessionBindings(config)
    docker = client_token = source = approvals = None
    if docker_config is not None:
        if NATIVE_RELEASE:
            raise ValueError("Stock Docker jobs are unavailable in the native release")
        from .docker_jobs import DockerJobs, load_docker_config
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
    if enable_classic_promotion:
        for evidence in (root, *details.paths.values()):
            if adoption.root == evidence or adoption.root in evidence.parents or evidence in adoption.root.parents:
                raise ValueError("Keep Git adoption state separate from the results store and Classic evidence")
        details.promotion = ClassicPromotion(details.reruns, adoption)
    jobs = launcher = execution = None
    providers = []
    session_state = root / "debug-sessions" if docker is not None or enable_replay else None
    primary = snapshot_loader(root, sessions, session_state, enable_annotations, open_replay_in_terminal)
    sources = [(state_label, primary)]
    roots = {root}
    for spec in overview_sources:
        label, separator, path = spec.partition("=")
        if not label.strip() or not separator or not path or len(label) > 100:
            raise ValueError("Use --overview-source 'LABEL=/absolute/path/to/store'")
        extra = store_root(Path(path))
        if extra in roots:
            raise ValueError("Each results store can appear once in All tests")
        if dtm_queue and (extra == spool or extra in spool.parents or spool in extra.parents):
            raise ValueError("Keep the Java dTM scheduler spool separate from every results store")
        roots.add(extra)
        extra_sessions = extra / "debug-sessions" if enable_replay else None
        sources.append((label.strip(), snapshot_loader(extra, session_state=extra_sessions,
                                                      open_replay_in_terminal=open_replay_in_terminal)))
    if demo_launch_state is not None:
        demo_root = store_root(demo_launch_state)
        if demo_root in roots:
            raise ValueError("Choose a separate demo results store.")
        demo_prefix = f"/sources/{len(sources)}"
        sources.append(("Example results", snapshot_loader(demo_root)))

    retention = Retention(Store(root))
    baseline_paths = (baseline_maintainer_credentials, baseline_admin_credentials)
    if any(baseline_paths) and state_dir is None:
        raise ValueError("Compiler baseline administration requires an explicit --state-dir.")
    if any(path is not None and path.resolve().is_relative_to(ROOT) for path in baseline_paths):
        raise ValueError("Keep compiler baseline credentials outside the OpenCTI checkout.")
    maintainer, baseline_admin = (Credential(path) if path is not None else None for path in baseline_paths)
    tokens = [grant.token for grant in (maintainer, baseline_admin) if grant is not None]
    if client_token is not None:
        tokens.append(client_token)
    if len(set(tokens)) != len(tokens):
        raise ValueError("Baseline administrators, maintainers and ordinary clients need distinct tokens.")
    baselines = CompilerBaselines(retention.store, maintainer, baseline_admin)

    def baseline_report(query, store, prefix=""):
        try:
            run = parse_qs(query, max_num_fields=1).get("run", [""])[0]
        except ValueError:
            run = ""
        if not re.fullmatch(r"[0-9a-f]{64}", run):
            raise APIError(400, "invalid_run", "Choose a retained run.")
        return safe_action(lambda: render_report(report(store.records(), run), prefix))

    classic_dispatch = ClassicLaunch(classic_launch, schedules.schedules, Store(root))
    if classic_start_config is not None and ROOT in classic_start_config.resolve().parents:
        raise ValueError("Keep the private Classic start configuration outside the checkout.")
    starts = ClassicStart(classic_start_config, schedules.schedules, root)
    site = legacy_url.rstrip("/") + "/" if legacy_url else None
    enrollment_href = "/test-adoption" if adoption else (site + "cgi-bin/addtest.cgi" if site else "/add-tests")
    if not adoption and not site:
        static["/add-tests"] = Route(read=lambda: html_page(
            '<!doctype html><title>Add tests</title><link rel="stylesheet" href="/dashboard.css">'
            '<main class="shell"><a href="/">OpenCTI</a><h1>Add tests</h1>'
            '<p>Ask the administrator to register the test repository and start the dashboard with '
            '<code>--adoption-config</code>. See “Adding regression and application tests” in the user guide.</p>'
            '<a href="/all-tests">All tests</a></main>'))
    add_tests = (f'<a class="nav-link" href="{escape(enrollment_href, quote=True)}">Add tests</a>'
                 if enrollment_href else "")

    def start_catalog():
        data = starts.catalog()
        for item in data["schedules"]:
            name = item["name"]
            schedule = schedules.schedules[name]
            item["native_url"] = classic_dispatch.href(name)
            if site and schedule["schema"] == "opencti.classic-schedule/v1":
                item["dtm_url"] = site + "dtm/www/cgi-bin/dTMState.php"
                item["legacy_url"] = site + "cgi-bin/start_tests.cgi?" + urlencode({"sched": schedule["schedule"]})
        return data

    def start_href(name):
        if name in configured_starts:
            return "/classic-start?" + urlencode({"start": name})
        return classic_dispatch.href(name)

    configured_starts = starts.sites
    classic_editor = ClassicAnnotations(failures, root) if enable_classic_annotations else None
    refresher = ClassicRefresh(failures, classic_refresh, root) if classic_refresh else None

    def resolve(path, query, headers):
        if managed and path.startswith("/v1/dtm/"):
            return managed.resolve(path, headers, server.intent_policy)
        if path.startswith("/v1/classic-start/") and classic_start_config is not None:
            match = re.fullmatch(r"/v1/classic-start/([A-Za-z0-9_-]{1,64})/(preview|[a-f0-9]{64})(/confirm)?", path)
            if query or not match or match[1] not in configured_starts:
                return None
            name, identifier, confirm = match.groups()
            if identifier == "preview":
                if confirm:
                    return None
                return protect_write(Route(write=lambda body: starts.preview(name, body), json_body=True,
                                           json_limit=2 * 1024 * 1024), primary.store)
            if confirm:
                return protect_write(Route(write=lambda: starts.confirm(name, identifier)), primary.store)
            return Route(write=lambda: starts.status(name, identifier))
        if dtm:
            route = dtm.resolve(path, query)
            if route:
                return route
        if classic_launch:
            route = classic_dispatch.resolve(path, query, launcher)
            if route:
                return route
        if files:
            route = files.resolve(path, query)
            if route:
                return route
        if details:
            route = details.resolve(path, query)
            if route:
                return protect_write(route, primary.store)
        if classic_editor:
            route = classic_editor.resolve(path, query)
            if route:
                return route
        if refresher:
            route = refresher.resolve(path, query)
            if route:
                return protect_write(route, primary.store)
        if failures.paths:
            route = failures.resolve(path, query)
            if route:
                return route
        if schedules.schedules:
            route = schedules.resolve(path, query, failures.paths, files, start_href)
            if route:
                return route
        if path == "/all-tests":
            options = query_options(query, len(sources))
            template = (ROOT / "web/all-tests.html").read_text(encoding="utf-8")
            template = template.replace("<!-- test-adoption -->", add_tests)

            def all_tests():
                listing, inventory = launcher.browse()
                return html_page(render_overview(template, sources, options, inventory, listing["tests"]))

            return Route(read=all_tests)
        if path == "/run-matrix":
            by_time, submission = matrix_query(query)
            template = (ROOT / "web/run-matrix.html").read_text(encoding="utf-8")

            def matrix_page():
                content = template.replace("<!-- retention -->",
                                           '<a class="nav-link" href="/admin/retention">Results retention</a>')
                content = content.replace("<!-- test-adoption -->", add_tests)
                if schedules.schedules:
                    content = content.replace("<!-- classic-schedules -->", CLASSIC_SCHEDULE_LINK)
                if managed:
                    content = content.replace("<!-- dtm-pilot -->", '<a class="nav-link" href="/dtm-pools">dTM pools</a><!-- dtm-pilot -->')
                if dtm:
                    content = content.replace("<!-- dtm-pilot -->", '<a class="nav-link" href="/dtm-pilot">dTM pilot</a>')
                if launcher is not None:
                    content = content.replace("<!-- launcher -->", LAUNCH_LINK + START_LINK)
                    try:
                        recent = launcher.recent()
                        for provider in providers:
                            recent.extend(provider.recent())
                        activity = render_activity(recent, submission, allow_dtm_cancel=dtm_queue is not None)
                    except (OSError, StoreError):
                        activity = '<p class="notice">Submission status unavailable; healthy results stores remain accessible.</p>'
                    content = content.replace("<!-- activity -->", activity)
                    content = content.replace("<!-- refresh -->", '<script src="/matrix-refresh.js" defer></script>')
                if dtm_queue:
                    policy = server.intent_policy
                    content = content.replace("<!-- intent -->",
                        f'<meta name="cti-browser-token" content="{policy.browser_token}">'
                        f'<meta name="cti-browser-intent" content="{policy.browser_intent}">')
                return html_page(render_matrix(content, sources, by_time=by_time, submission=submission))

            return Route(read=matrix_page)
        if path == "/baseline-comparison":
            return Route(read=lambda: baseline_report(query, primary.store))
        route = baselines.resolve(path, retention)
        if route is not None:
            return protect_write(route, primary.store)
        match = re.fullmatch(r"/sources/([1-9][0-9]{0,5})(/.*)", path)
        if match:
            index, subpath = int(match[1]), match[2]
            if index >= len(sources):
                return None
            if subpath == "/":
                return Route(read=lambda: dashboard_page(server.intent_policy if enable_replay else None,
                                                         enable_launcher=launch_enabled))
            if subpath == "/baseline-comparison":
                return Route(read=lambda: baseline_report(query, sources[index][1].store, f"/sources/{index}"))
            if subpath in ("/run-progress", "/triage"):
                return Route(read=lambda: browser_page(subpath[1:] + ".html", server.intent_policy if enable_replay else None))
            replay = re.fullmatch(r"/v1/attempts/([0-9a-f]{64})/h20-replay", subpath)
            if replay:
                return Route(read=lambda: launcher.h20_replay_status(replay[1], RemoteGpu(sources[index][1]().store)))
            route = sources[index][1]().resolve(subpath, query, headers, enable_replay=enable_replay)
            if enable_replay and route and route.write and re.fullmatch(
                    r"/v1/attempts/[0-9a-f]{64}/(?:session|triage-replay)", subpath):
                return protect_write(route, sources[index][1].store)
            return Route(read=route.read) if route and route.read else None
        if launcher.demo:
            replay = re.fullmatch(r"/v1/attempts/([0-9a-f]{64})/h20-replay", path)
            if replay:
                return Route(read=lambda: launcher.h20_replay_status(replay[1], RemoteGpu(Store(root))))
        enrollment = re.fullmatch(r"/v1/adoption-plans/([0-9a-f]{64})/catalog", path)
        if adoption and enrollment:
            # Use the same private, intent-checked POST as the review itself.
            return protect_write(Route(write=lambda: launcher.enrollment(adoption.review(enrollment[1]))),
                                 primary.store)
        if adoption and path.startswith("/v1/repositories/") and not query:
            route = adoption.repositories.resolve(path)
            return protect_write(route, primary.store) if route else None
        for service in (jobs, adoption, *providers, launcher, execution, retention):
            route = service.resolve(path) if service is not None else None
            if route is not None:
                # The H20 handler verifies the store itself after producing
                # diagnostics for the selected attempt's unavailable inputs.
                if service is launcher and re.fullmatch(r"/v1/attempts/[0-9a-f]{64}/h20-replay", path):
                    return route
                store = launcher.store if launcher.demo and service is launcher else primary.store
                return protect_write(route, store)
        return protect_write(primary().resolve(path, query, headers, enable_replay=enable_replay), primary.store)
    static.update({
        "/dashboard.css": Route(read=lambda: Payload((ROOT / "web/dashboard.css").read_bytes(), "text/css")),
        "/admin/retention": Route(read=lambda: browser_page("retention.html", server.intent_policy,
                                                            [("<!-- store-path -->", escape(str(root)))])),
        "/retention.css": Route(read=lambda: Payload((ROOT / "web/retention.css").read_bytes(), "text/css")),
        "/retention.js": Route(read=lambda: Payload((ROOT / "web/retention.js").read_bytes(), "text/javascript")),
        "/dashboard.js": Route(read=lambda: Payload((ROOT / "web/dashboard.js").read_bytes(), "text/javascript")),
        "/triage": Route(read=lambda: browser_page("triage.html", server.intent_policy)),
        "/triage.js": Route(read=lambda: Payload((ROOT / "web/triage.js").read_bytes(), "text/javascript")),
        "/triage.css": Route(read=lambda: Payload((ROOT / "web/triage.css").read_bytes(), "text/css")),
        "/run-progress": Route(read=lambda: browser_page("run-progress.html", server.intent_policy)),
        "/run-progress.js": Route(read=lambda: Payload((ROOT / "web/run-progress.js").read_bytes(), "text/javascript")),
        "/run-progress.css": Route(read=lambda: Payload((ROOT / "web/run-progress.css").read_bytes(), "text/css")),
        "/registries": Route(read=lambda: registries_page(registries)),
        "/registries.js": Route(read=lambda: Payload((ROOT / "web/registries.js").read_bytes(), "text/javascript")),
        "/v1/registries/options": Route(read=lambda: registries["options"]),
        "/v1/registries/results": Route(read=lambda: registries["results"]),
    })
    if adoption:
        from .enrollment import allowed_options, preview
        options = registries["options"]
        classic_add = (f'<a href="{escape(legacy_url.rstrip("/") + "/cgi-bin/addtest.cgi", quote=True)}" '
                       'target="_blank" rel="noopener">Classic Add tests for site repositories</a>') if legacy_url else ""
        static.update({
            "/test-adoption": Route(read=lambda: browser_page("test-adoption.html", server.intent_policy,
                                                               [("<!-- classic-add -->", classic_add)])),
            "/v1/adoption-plans/units": Route(write=lambda: {"units": adoption.regression_units(),
                                                             "options": allowed_options(options)}),
            "/v1/adoption-plans/regression": protect_write(
                Route(write=lambda body: preview(adoption, body, options), json_body=True, json_limit=MAX_PLAN),
                primary.store),
            "/test-adoption.js": Route(read=lambda: Payload((ROOT / "web/test-adoption.js").read_bytes(), "text/javascript")),
            "/test-adoption.css": Route(read=lambda: Payload((ROOT / "web/test-adoption.css").read_bytes(), "text/css")),
        })
    if schedules.schedules:
        static.update({
            "/classic-schedule": Route(read=lambda: browser_page("classic-schedule.html", None)),
            "/classic-schedule.js": Route(read=lambda: Payload((ROOT / "web/classic-schedule.js").read_bytes(), "text/javascript")),
            "/classic-schedule.css": Route(read=lambda: Payload((ROOT / "web/classic-schedule.css").read_bytes(), "text/css")),
        })
    if dtm:
        static.update({
            "/dtm-pilot": Route(read=lambda: browser_page("dtm-pilot.html", server.intent_policy)),
            "/dtm-pilot.js": Route(read=lambda: Payload((ROOT / "web/dtm-pilot.js").read_bytes(), "text/javascript")),
        })
    if failures.paths:
        static.update({
            "/classic-failures": Route(read=lambda: browser_page("classic-failures.html", server.intent_policy
                                                                  if refresher or (details and details.promotion) else None)),
            "/classic-failures.js": Route(read=lambda: Payload((ROOT / "web/classic-failures.js").read_bytes(), "text/javascript")),
            "/classic-failures.css": Route(read=lambda: Payload((ROOT / "web/classic-failures.css").read_bytes(), "text/css")),
        })
    if classic_editor:
        static.update({
            "/classic-known-failures": Route(read=lambda: browser_page("classic-known-failures.html", server.intent_policy)),
            "/classic-known-failures.js": Route(read=lambda: Payload((ROOT / "web/classic-known-failures.js").read_bytes(),
                                                                    "text/javascript")),
            "/classic-known-failures.css": Route(read=lambda: Payload((ROOT / "web/classic-known-failures.css").read_bytes(), "text/css")),
        })
    if details:
        static.update({
            "/classic-failure-details": Route(read=lambda: browser_page("classic-failure-details.html",
                                                                        server.intent_policy if details.promotion else None)),
            "/classic-failure-details.js": Route(read=lambda: Payload(
                (ROOT / "web/classic-failure-details.js").read_bytes(), "text/javascript")),
            "/classic-failure-details.css": Route(read=lambda: Payload(
                (ROOT / "web/classic-failure-details.css").read_bytes(), "text/css")),
        })
    if files:
        static.update({
            "/classic-file": Route(read=lambda: browser_page("classic-file.html", None)),
            "/classic-file.js": Route(read=lambda: Payload((ROOT / "web/classic-file.js").read_bytes(), "text/javascript")),
        })
    server = LocalServer(port, static, resolver=resolve)
    try:
        if docker is not None:
            jobs = DockerJobs(Store(root), docker, source, approvals)
            server.on_close = jobs.close
        if launch_enabled:
            if riscv_worker_config is not None and ROOT in riscv_worker_config.resolve().parents:
                raise ValueError('RISC-V worker configuration must be outside the checkout')
            stores = [load.store for _, load in sources]
            providers.append(RiscvJobs(Store(root), stores, riscv_worker_config))
            labels = {}
            for option in compiler_labels:
                image, equals, label = option.partition("=")
                if not equals or not re.fullmatch(r"sha256:[0-9a-f]{64}", image) or not label.strip() or len(label) > 100:
                    raise ValueError("Use --compiler-label 'sha256:IMAGE_ID=VERSION'")
                labels[image] = label.strip()
            presets = {}
            for option in launch_presets:
                preset, equals, plan = option.partition("=")
                preset = preset.strip()
                if (not equals or not re.fullmatch(r"[a-f0-9]{64}", plan) or not preset or preset == DEFAULT_PRESET
                        or len(preset) > 64 or preset.startswith(CLASSIC_PRESET_PREFIX)):
                    raise ValueError("Use --launch-preset 'NAME=PLAN_ID'")
                presets.setdefault(plan, set()).add(preset)
            classic_dispatch.add_presets(presets)
            h20 = None
            if h20_launch_config is not None:
                config = h20_launch_config.absolute()
                if ROOT in config.resolve().parents:
                    raise ValueError("H20 launch configuration must be outside the checkout")
                h20 = H20Launch(config)
                reserved = {provider.machine_id for provider in providers} | ({DTM} if dtm_queue else set())
                if h20.machines.keys() & reserved:
                    raise ValueError("Execution providers must have distinct target machine IDs")
            if demo_launch_state is not None:
                launcher = TestLauncher(ROOT, Store(demo_root), stores, {}, demo=True, result_prefix=demo_prefix, providers=providers, inventory_sources=sources)
            else:
                launcher = TestLauncher(ROOT, Store(root), stores, labels, presets, h20, providers=providers,
                                        catalog_only=catalog_only, inventory_sources=sources, dtm=dtm_queue)
            if adoption and not launcher.demo:
                launcher.git_sources = adoption.repositories
            execution = ProviderRoutes([
                WebQueueProvider("local-docker", "local", launcher),
                SshProvider(providers[0], catalog_only),
                WebQueueProvider("slurm", "h20", launcher),
                *([WebQueueProvider(DTM, DTM, launcher)] if dtm_queue else []),
            ])
            previous_close = server.on_close

            def close():
                launcher.close()
                for provider in providers:
                    provider.close()
                if previous_close:
                    previous_close()

            server.on_close = close
            server.routes.update({
                "/launch": Route(read=lambda: browser_page("launch.html", server.intent_policy,
                                                            [("<!-- test-adoption -->", add_tests),
                                                             ("<!-- classic-start -->", START_LINK)])),
                "/classic-start": Route(read=lambda: browser_page("classic-start.html", server.intent_policy,
                    [("<!-- test-adoption -->", add_tests),
                     ("<!-- classic-schedules -->", CLASSIC_SCHEDULE_LINK if schedules.schedules else "")])),
                "/v1/classic-start": Route(write=start_catalog),
                "/classic-start.js": Route(read=lambda: Payload((ROOT / "web/classic-start.js").read_bytes(), "text/javascript")),
                "/classic-start.css": Route(read=lambda: Payload((ROOT / "web/classic-start.css").read_bytes(), "text/css")),
                "/launch.css": Route(read=lambda: Payload((ROOT / "web/launch.css").read_bytes(), "text/css")),
                "/launch.js": Route(read=lambda: Payload((ROOT / "web/launch.js").read_bytes(), "text/javascript")),
                "/matrix-refresh.js": Route(read=lambda: Payload((ROOT / "web/matrix-refresh.js").read_bytes(), "text/javascript")),
            })
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        server.intent_policy = IntentPolicy(origin, token_urlsafe(32), token_urlsafe(32),
                                            client_token or token_urlsafe(32))
        if dtm_pool_root is not None:
            from .dtm_managed import Managed
            managed = Managed(dtm_pool_root.absolute(), primary.store)
            prior = server.on_close

            def close_managed():
                managed.close()
                if prior:
                    prior()

            server.on_close = close_managed
            server.routes.update({
                "/dtm-pools": Route(read=lambda: browser_page("dtm-pools.html", server.intent_policy)),
                "/dtm-pools.js": Route(read=lambda: Payload((ROOT / "web/dtm-pools.js").read_bytes(), "text/javascript")),
                "/dtm-pools.css": Route(read=lambda: Payload((ROOT / "web/dtm-pools.css").read_bytes(), "text/css")),
            })
    except (OSError, ValueError):
        for provider in providers:
            provider.close()
        server.server_close()
        raise
    server.routes["/"] = Route(read=lambda: dashboard_page(server.intent_policy, enable_annotations, launch_enabled,
                                                           legacy_url, bool(schedules.schedules), add_tests))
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
    parser.add_argument("--state-label", default="Current store", help="label for --state-dir in All tests")
    parser.add_argument("--classic-schedule", action="append", default=[], metavar="NAME=PATH",
                        help="register an exported Classic schedule JSON, repeatable")
    parser.add_argument("--classic-failures", action="append", default=[], metavar="NAME=PATH",
                        help="register a failure-cache export for a Classic schedule, repeatable")
    parser.add_argument("--classic-artifact-root", action="append", default=[], metavar="PATH",
                        help="permit native reads of registered Classic files below an absolute directory, repeatable")
    parser.add_argument("--classic-triage-log", action="append", default=[], metavar="NAME=PATH",
                        help="attach a triage log under an artifact root to a registered schedule, repeatable")
    parser.add_argument("--classic-file", action="append", default=[], metavar="NAME=PATH",
                        help="register a staged file such as a dTM log for a schedule, repeatable")
    parser.add_argument("--classic-build", action="append", default=[], metavar="NAME=UNIT=PATH",
                        help="register a docVar harness output and report directory under an artifact root")
    parser.add_argument("--classic-option-var", action="append", default=[], metavar="KEY=PATH",
                        help="set CTI_HOME or CTI_GROUPS for literal option includes")
    parser.add_argument("--classic-link-origin", help="match Terminal registrations without enabling Classic web links")
    parser.add_argument("--classic-registry-dir", type=Path, help="read the four site reference files at startup")
    parser.add_argument("--classic-launch", action="append", default=[], metavar="NAME=PLAN_ID",
                        help="bind a registered Classic schedule to a local native plan, repeatable")
    parser.add_argument("--classic-start-config", type=Path,
                        help="private configuration of approved site schedules, machines, users and recipients")
    parser.add_argument("--dtm-pilot-spool", type=Path, help="private spool for an isolated Linux dTM pilot")
    parser.add_argument("--dtm-pilot-port", type=int, help="loopback port of that Java scheduler")
    parser.add_argument("--dtm-pool-root", type=Path, help="private managed Java dTM inventory and spool")
    parser.add_argument("--dtm-provider-root", type=Path, help="private spool for the local Java dTM execution provider")
    parser.add_argument("--classic-details", action="append", default=[], metavar="NAME=PATH",
                        help="register a read-only Classic per-test details archive, repeatable")
    parser.add_argument("--classic-rerun", action="append", default=[], metavar="NAME=CASE_ID=ATTEMPT_ID",
                        help="bind a captured Classic failure to a corresponding native attempt, repeatable")
    parser.add_argument("--enable-classic-promotion", action="store_true",
                        help="allow reviewed baseline staging for linked Classic failures in a Git adoption checkout")
    parser.add_argument("--classic-failure-links", type=Path, help="exported catalog of Classic Terminal bindings")
    parser.add_argument("--legacy-dashboard-url", help="optional site-owned legacy dashboard base URL for the primary store")
    parser.add_argument("--overview-source", action="append", default=[], metavar="LABEL=PATH",
                        help="additional retained store for All tests, repeatable")
    parser.add_argument("--classic-refresh", action="append", default=[], metavar="NAME",
                        help="enable private weekday refresh for a registered v2 failure export (repeatable)")
    parser.add_argument("--enable-classic-annotations", action="store_true",
                        help="enable local Classic annotations and imports for editable failure exports")
    parser.add_argument("--enable-annotations", action="store_true", help="allow local known-failure edits for --state-dir")
    parser.add_argument("--enable-replay", action="store_true", help="open verified debugging sessions from configured stores")
    parser.add_argument("--open-replay-in-terminal", action="store_true", help="attach new replay sessions in macOS Terminal")
    parser.add_argument("--enable-launcher", action="store_true", help="enable local browser test submission")
    parser.add_argument("--demo-launch-state", type=Path, help="enable sample submissions in a separate demo results store")
    parser.add_argument("--compiler-label", action="append", default=[], metavar="IMAGE=VERSION",
                        help="display name for a pinned compiler image in Submit tests")
    parser.add_argument("--launch-preset", action="append", default=[], metavar="NAME=PLAN_ID",
                        help="add a named options preset using a retained native plan, repeatable")
    parser.add_argument("--riscv-worker-config", type=Path, help="private SSH verification worker configuration")
    parser.add_argument("--h20-launch-config", type=Path, help="private configuration for approved H20 test submissions")
    parser.add_argument("--baseline-maintainer-credentials", type=Path, help="private grant for compiler baseline approvals")
    parser.add_argument("--baseline-admin-credentials", type=Path, help="private grant for retiring and pruning compiler baselines")
    args = parser.parse_args()
    try:
        port = load_port(args.config)
        if args.port is not None:
            port = valid_port(args.port)
        server = make_server(port, args.state_dir, args.session_bindings, args.docker_config,
                             args.adoption_config, args.overview_source, args.state_label, args.enable_annotations,
                             args.enable_replay, args.open_replay_in_terminal, args.enable_launcher, args.compiler_label,
                             args.launch_preset, args.h20_launch_config, args.demo_launch_state, args.legacy_dashboard_url, args.riscv_worker_config,
                             classic_schedules=args.classic_schedule, classic_failures=args.classic_failures,
                             classic_failure_links=args.classic_failure_links,
                             enable_classic_annotations=args.enable_classic_annotations, classic_details=args.classic_details,
                             classic_refresh=args.classic_refresh, classic_start_config=args.classic_start_config,
                             classic_artifact_roots=args.classic_artifact_root, classic_launch=args.classic_launch,
                             classic_triage_logs=args.classic_triage_log, classic_builds=args.classic_build,
                             classic_option_vars=args.classic_option_var, classic_link_origin=args.classic_link_origin,
                             classic_registry_dir=args.classic_registry_dir, classic_files=args.classic_file,
                             dtm_pilot_spool=args.dtm_pilot_spool, dtm_pilot_port=args.dtm_pilot_port,
                             classic_rerun=args.classic_rerun, enable_classic_promotion=args.enable_classic_promotion,
                             dtm_provider_root=args.dtm_provider_root, dtm_pool_root=args.dtm_pool_root,
                             baseline_maintainer_credentials=args.baseline_maintainer_credentials,
                             baseline_admin_credentials=args.baseline_admin_credentials)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    signal.signal(signal.SIGTERM, interrupt)
    with server:
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        print(f"OpenCTI listening on {base_url}", flush=True)
        if args.demo_launch_state is not None:
            print(f"Submit tests demo  {base_url}/launch", flush=True)
            if port == 0:
                print(f"Run matrix  {base_url}/run-matrix?view=times", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
