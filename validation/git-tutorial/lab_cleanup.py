"""Release only workers and replay sessions belonging to a private tutorial store."""

import subprocess
import sys

from cti.backends.docker import DockerWorker, STORE_LABEL
from cti.native_catalog import retained_plan
from cti.records import identity
from cti.store import canonical, sha256
from tools.cti_session.cli import OWNER, SessionError, Sessions

CLEANUP_ERRORS = (OSError, ValueError, KeyError, SessionError, subprocess.SubprocessError)


def remove_worker(store, records, scope, owner, attempt):
    dispatch = attempt["native_dispatch"]
    if dispatch["scope"] != scope:
        raise ValueError("dispatch belongs to a different store")
    plan = retained_plan(store, attempt["native_plan_id"], records)
    worker = DockerWorker(plan["image_id"], platform=plan["platform"])
    # An absent container on a different engine says nothing about this lab.
    if worker.engine_id() != dispatch["engine"]:
        raise ValueError("dispatch belongs to a different Docker engine")
    name = f"opencti-native-{scope[:16]}-{owner}"
    # The daemon may have created the worker before the harness committed its ID.
    # inspect checks the name, store, attempt, image and any previously bound ID.
    container = worker.inspect(name, owner, scope, dispatch["container_id"])
    if container is None:
        return
    if container.state == "running":
        worker.stop(container)
    worker.remove(container)


def release_resources(store):
    """Drain the server first. Keep the registry if Docker cannot confirm cleanup."""
    scope = sha256(canonical(str(store.root.resolve())))
    registry_root = store.root / "debug-sessions"
    if registry_root.is_symlink():
        raise ValueError("refusing to follow a linked session registry")
    sessions = Sessions(registry_root)
    failures = []

    def attempt_cleanup(label, function, *args, **kwargs):
        try:
            function(*args, **kwargs)
        except CLEANUP_ERRORS as exc:
            failures.append(f"{label}: {exc}")

    def verify_empty(resource, label):
        args = ("container", "ls", "--all", "--no-trunc") if resource == "container" else ("volume", "ls")
        found = DockerWorker.cli(*args, "--quiet", "--filter", "label=" + label).stdout.split()
        if found:
            raise ValueError("still present: " + ", ".join(item.decode() for item in found))

    records = store.records()
    attempts = {identity("attempt", row["key"]): row["data"] for row in records
                if row["kind"] == "attempt" and "native_dispatch" in row["data"]}
    for owner, attempt in attempts.items():
        attempt_cleanup(owner, remove_worker, store, records, scope, owner, attempt)
    if not failures:
        for registry in sessions.root.glob("*/session.json"):
            session = registry.parent.name
            attempt_cleanup(session, sessions.remove, session, quiet=True)
    # A successful image untag does not establish that no worker still holds it.
    attempt_cleanup("native workers", verify_empty, "container", f"{STORE_LABEL}={scope}")
    for resource in ("container", "volume"):
        attempt_cleanup("replay " + resource, verify_empty, resource, f"{OWNER}.store={sessions.owner}")
    for failure in failures:
        print(f"Docker lab cleanup failed for {failure}", file=sys.stderr, flush=True)
    return not failures
