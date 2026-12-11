"""Common lifecycle API backed by the existing durable execution controllers."""

from dataclasses import dataclass
import re
from typing import Optional, Protocol, TypedDict

from .api import APIError, Route
from .dtm_provider import TARGET as DTM
from .records import StoreError, identity
from .riscv_jobs import CAMPAIGN as SSH_CAMPAIGN
from .test_launcher import LOCAL, QUEUE

VERSION = "opencti.execution-provider/v1"
ROOT = "/v1/execution-providers"
TICKET_PATTERN = r"[0-9a-f]{32}"


class CheckReport(TypedDict):
    connection: Optional[dict]
    status: Optional[dict]


class Capabilities(TypedDict):
    provider: str
    schema: str
    machines: list[dict]
    profiles: list[dict]
    operations: dict[str, bool]
    cancellation_reason: Optional[str]


class Lifecycle(TypedDict):
    submission: str
    execution: str
    transfer: str
    publication: str
    reservation_id: Optional[str]


class ChildJob(TypedDict):
    run_id: str
    state: str
    tests: list[str]
    cancel_requested: bool
    message: Optional[str]
    scheduler_job: Optional[str]
    lifecycle: Lifecycle


class ProviderJob(TypedDict):
    provider: str
    id: str
    state: str
    children: list[ChildJob]


class AttemptResult(TypedDict):
    attempt_id: str
    test: str
    verdict: str
    evidence: str
    artifacts: str


class ChildCollection(TypedDict):
    run_id: str
    state: str
    results: Optional[str]
    attempts: list[AttemptResult]


class Collection(TypedDict):
    provider: str
    id: str
    state: str
    children: list[ChildCollection]


class ExecutionProvider(Protocol):
    id: str

    def capabilities(self) -> Capabilities: ...
    def check(self, selection: dict) -> CheckReport: ...
    def submit(self, selection: dict) -> ProviderJob: ...
    def query(self, ticket: str) -> ProviderJob: ...
    def cancel(self, ticket: str) -> ProviderJob: ...
    def collect(self, ticket: str) -> Collection: ...


def unavailable():
    return APIError(404, "provider_job_not_found", "This provider has no submission with that ID.")


def state_summary(states):
    distinct = set(states)
    if len(distinct) == 1:
        return states[0]
    for active in ("unknown", "cancelling", "collecting", "running", "preflighting", "queued"):
        if active in distinct:
            return active
    return "incomplete"


def job_lifecycle(provider, job, publication):
    state = job["state"]
    scheduler = job.get("observed")
    execution = scheduler or job.get("remote_execution")
    if execution is None:
        execution = ("not_started" if state in {"planned", "queued", "submitting"} else
                     "unknown" if state == "collecting" else state)
    submission = "recorded"
    if scheduler or execution in {"preflighting", "running", "completed", "preflight_failed"}:
        submission = "accepted"
    if provider == "slurm" and job.get("submission_started") and not scheduler:
        submission = "uncertain"
    elif execution == "unknown" and submission == "recorded":
        submission = "uncertain"
    elif state == "cancelled" and submission == "recorded":
        submission = "withdrawn"

    if provider in {"local-docker", DTM}:
        transfer = "local"
    elif provider == "slurm" and job.get("remote_ack") in {"pending", "acknowledged"}:
        transfer = "verified"
    elif provider == "slurm" and job.get("allocation") == "released":
        transfer = "retrying" if job.get("missing") or job.get("connection") == "unknown" else "collecting"
    elif provider == "ssh" and job.get("transfer"):
        transfer = job["transfer"]
    elif publication == "verified":
        transfer = "verified"  # A receipt written by an older SSH controller.
    else:
        transfer = "unavailable" if publication == "unavailable" else "pending"
    return {"submission": submission, "execution": execution, "transfer": transfer,
            "publication": publication, "reservation_id": job.get("reservation_id")}


def describe_job(provider, ticket, jobs, public_receipts=None) -> ProviderJob:
    # Preserve separate child states when a browser selection maps to several
    # native plans or Slurm allocations.
    aliases = {"planned": "queued", "submitting": "preflighting"}
    children = []
    public_receipts = public_receipts or {}
    for job in jobs:
        children.append({
            "run_id": job["run_id"], "state": aliases.get(job["state"], job["state"]),
            "tests": job["tests"], "cancel_requested": job.get("cancel_requested", False),
            "message": job.get("error"),
            "scheduler_job": job.get("scheduler_job") or job.get("slurm_job"),
            "lifecycle": job_lifecycle(provider, job, public_receipts.get(job["run_id"], "pending")),
        })
    return {"provider": provider, "id": ticket, "state": state_summary([j["state"] for j in children]),
            "children": children}


def retained_results(store, job: ProviderJob, *, prefix="", records=None) -> Collection:
    """Read durable receipts without starting, polling, or resubmitting jobs."""
    runs, attempts, manifests, acknowledgements = {}, {}, {}, {}
    for record in store.records() if records is None else records:
        key = record["key"]
        kind = record["kind"]
        if kind == "run":
            runs[identity("run", key)] = record["data"]
        elif kind == "attempt":
            attempts.setdefault(identity("run", key[:2]), {})[tuple(key)] = record["data"]
        elif kind == "manifest":
            manifests[tuple(key)] = record
        elif kind == "collection":
            acknowledgements[tuple(key)] = record["data"]
    children = []
    for child in job["children"]:
        run = runs.get(child["run_id"])
        evidence = []
        for key, item in attempts.get(child["run_id"], {}).items():
            manifest = manifests.get(key)
            if manifest is None:
                continue
            acknowledgement = acknowledgements.get(key)
            if acknowledgement:
                verified = (acknowledgement["state"] == "acknowledged"
                            and acknowledgement["manifest_version"] == manifest["version"])
            else:
                # Native SSH imports results in one local transaction without
                # a separate collection acknowledgement record.
                verified = manifest["data"]["state"] == "verified"
            attempt_id = identity("attempt", list(key))
            evidence.append({"attempt_id": attempt_id, "test": key[2], "verdict": item["status"],
                             "evidence": "verified" if verified else "partial",
                             "artifacts": f"{prefix}/v1/attempts/{attempt_id}/artifacts"})
        terminal = child["state"] in {"cancelled", "completed", "incomplete", "preflight_failed", "error"}
        complete = terminal and set(child["tests"]) <= {
            item["test"] for item in evidence if item["evidence"] == "verified"
        } and all(item["evidence"] == "verified" for item in evidence)
        if complete and evidence:
            state = "verified"
        elif evidence:
            state = "partial"
        else:
            state = "unavailable" if terminal else "pending"
        children.append({"run_id": child["run_id"], "state": state,
                         "results": f"{prefix}/?run={child['run_id']}" if run is not None and evidence else None,
                         "attempts": evidence})
    states = {child["state"] for child in children}
    if len(states) == 1:
        state = children[0]["state"]
    elif states & {"partial", "verified"}:
        state = "partial"
    else:
        state = "pending"
    return {"provider": job["provider"], "id": job["id"], "state": state, "children": children}


def describe_with_receipts(store, records, provider, ticket, jobs):
    status = describe_job(provider, ticket, jobs)
    receipt = retained_results(store, status, records=records)
    return describe_job(provider, ticket, jobs,
                        {child["run_id"]: child["state"] for child in receipt["children"]})


def operations(enabled, *, cancel):
    return {"capabilities": True, "check": enabled, "submit": enabled,
            "query": True, "cancel": cancel, "collect": True}


def machine_options(catalog, machine_ids):
    return {"machines": [m for m in catalog["machines"] if m["id"] in machine_ids],
            "profiles": [c for c in catalog["compilers"] if c["machine"] in machine_ids]}


def check_selection(selection, machines):
    machine = selection.get("machine")
    compiler = selection.get("compiler")
    if (set(selection) - {"machine", "compiler"} or not isinstance(machine, str) or machine not in machines
            or (compiler is not None and not isinstance(compiler, str))):
        raise APIError(400, "invalid_provider_selection", "Choose a machine and an optional compiler profile for this provider.")
    return machine, compiler


@dataclass
class WebQueueProvider:
    id: str
    target: str
    launcher: object

    def machines(self):
        if self.target == LOCAL:
            return set() if self.launcher.demo else {LOCAL}
        if self.target == DTM:
            return {DTM} if self.launcher.dtm else set()
        return set(self.launcher.h20.machines) if self.launcher.h20 else set()

    def capabilities(self):
        machines = self.machines()
        writable = not (self.launcher.catalog_only or self.launcher.demo)
        return {"provider": self.id, "schema": VERSION,
                **machine_options(self.launcher.catalog(), machines),
                "operations": operations(bool(machines) and writable, cancel=writable),
                "cancellation_reason": None if writable else "Live execution is disabled for this service."}

    def check(self, selection):
        self.require_live()
        machine, compiler = check_selection(selection, self.machines())
        if self.target == LOCAL:
            return self.launcher.probe_local({"compiler": compiler})
        if self.target == DTM:
            return self.launcher.dtm.probe(compiler, self.launcher)
        info = self.launcher.h20.machines[machine]
        if compiler is not None and compiler not in info["toolchains"]:
            raise APIError(400, "unknown_profile", "Choose a registered Slurm compiler profile.")
        status = next(item["status"] for item in self.launcher.h20.catalog()["machines"] if item["id"] == machine)
        return {"connection": None, "status": status}

    def require_live(self):
        if self.launcher.catalog_only:
            raise APIError(403, "submission_disabled", "This service exposes inventory only.")

    def submit(self, selection):
        self.require_live()
        machine = selection.get("machine")
        if not isinstance(machine, str) or machine not in self.machines():
            raise APIError(400, "invalid_provider_selection", "Choose a registered machine for this provider.")
        result = self.launcher.submit(selection)
        return self.query(result["id"])

    def query(self, ticket):
        try:
            records = self.launcher.store.records()
            result = self.launcher.status(ticket, records)
        except APIError as exc:
            if exc.code == "launch_not_found":
                raise unavailable() from exc
            raise
        if not result["jobs"] or any(job["target"] != self.target for job in result["jobs"]):
            raise unavailable()
        return describe_with_receipts(self.launcher.store, records, self.id, ticket, result["jobs"])

    def cancel(self, ticket):
        self.require_live()
        self.query(ticket)
        self.launcher.cancel_provider_ticket(ticket, self.target)
        return self.query(ticket)

    def collect(self, ticket):
        return retained_results(self.launcher.store, self.query(ticket), prefix=self.launcher.result_prefix)


@dataclass
class SshProvider:
    jobs: object
    catalog_only: bool
    id: str = "ssh"

    def capabilities(self):
        return {"provider": self.id, "schema": VERSION,
                **machine_options(self.jobs.catalog(), {self.jobs.machine_id}),
                "operations": operations(not self.catalog_only and bool(self.jobs.config), cancel=False),
                "cancellation_reason": "The SSH gateway has no durable cancellation operation."}

    def require_live(self):
        if self.catalog_only:
            raise APIError(403, "submission_disabled", "This service exposes inventory only.")

    def check(self, selection):
        self.require_live()
        _, compiler = check_selection(selection, {self.jobs.machine_id})
        result = self.jobs.probe(compiler)
        return {"connection": {key: result[key] for key in ("state", "code", "message")},
                "status": result.get("profile")}

    def submit(self, selection):
        self.require_live()
        result = self.jobs.submit(selection)
        return self.query(result["id"])

    def query(self, ticket):
        records = self.jobs.store.records()
        job = self.jobs.job(ticket, records)
        if job is None:
            raise unavailable()
        child = {"run_id": identity("run", [SSH_CAMPAIGN, "web-" + ticket]), "state": job["state"],
                 "tests": job["selection"]["tests"], "error": job.get("error"),
                 "remote_execution": job.get("remote_execution"), "transfer": job.get("transfer")}
        return describe_with_receipts(self.jobs.store, records, self.id, ticket, [child])

    def cancel(self, ticket):
        self.require_live()
        self.query(ticket)
        raise APIError(409, "cancellation_unsupported", "The SSH gateway has no durable cancellation operation.")

    def collect(self, ticket):
        return retained_results(self.jobs.store, self.query(ticket))


class ProviderRoutes:
    def __init__(self, providers: list[ExecutionProvider]):
        self.providers = {provider.id: provider for provider in providers}

    @staticmethod
    def call(operation, *args):
        try:
            return operation(*args)
        except (OSError, StoreError) as exc:
            raise APIError(503, "provider_store_unavailable", "Provider results or submissions could not be verified.") from exc

    def resolve(self, path) -> Optional[Route]:
        if path == ROOT:
            return Route(read=lambda: {"schema": VERSION, "providers": list(self.providers)})
        match = re.fullmatch(ROOT + rf"/([a-z-]+)/(capabilities|check|jobs(?:/({TICKET_PATTERN})(?:/(cancel|results))?)?)", path)
        if not match:
            return None
        name, operation, ticket, detail = match.groups()
        provider = self.providers.get(name)
        if provider is None:
            return None
        if operation == "capabilities":
            return Route(read=lambda: self.call(provider.capabilities))
        if operation == "check":
            return Route(write=lambda body: self.call(provider.check, body), json_body=True)
        if ticket is None:
            return Route(write=lambda body: self.call(provider.submit, body), json_body=True)
        if detail == "cancel":
            return Route(write=lambda: self.call(provider.cancel, ticket))
        if detail == "results":
            return Route(read=lambda: self.call(provider.collect, ticket))
        return Route(read=lambda: self.call(provider.query, ticket))
