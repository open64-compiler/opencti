"""Build portable debugging sessions from acknowledged local Docker evidence."""

from http import HTTPStatus
from io import BytesIO
from pathlib import Path
import posixpath
import shlex
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
import tarfile

from tools.cti_session.capture import SessionError
from tools.cti_session.cli import Sessions
from tools.cti_session.dashboard import TERMINAL_SCRIPT
from tools.cti_session.portable import bundle_bytes, document

from .adapters import native_dsl
from .adapters.native_regression import REPLAY_COMPILE_PHASES
from .api import APIError, Payload
from .ingest import BINARY_LIMIT, ROOT, archive_files, row
from .records import StoreError
from .snapshots import Entry, INPUT_ROOT, OUTPUT_ROOT, archive_entries, file_bytes, link_destination, pack, test_paths, work_links
from .store import canonical, sha256

BASELINE = "/tmp/opencti/replay-baseline"


def portable_sources(records):
    """Resolve a bundle source only from the latest verified collection for that attempt."""
    runs = {tuple(row["key"]): row["data"] for row in records if row["kind"] == "run"}
    manifests = {tuple(row["key"]): row for row in records if row["kind"] == "manifest"}
    collections = {tuple(row["key"]): row["data"] for row in records if row["kind"] == "collection"}
    attempts = {tuple(row["key"]): row["data"] for row in records if row["kind"] == "attempt"}
    pins = {row["key"][0]: row["data"].get("roles", {}) for row in records if row["kind"] == "pin"}
    for key, collection in collections.items():
        run = runs.get(key[:2], {})
        plan = run.get("docker_plan", {})
        job = run.get("docker_job", {})
        manifest = manifests.get(key, {})
        native = attempts.get(key, {}).get("native_replay")
        if native is not None:
            attempt_id = sha256(canonical(["attempt", key]))
            roles = pins.get("native-retention:" + attempt_id, {})
            if (collection["state"] == "acknowledged" and manifest.get("version") == collection["manifest_version"]
                    and manifest["data"]["state"] == "verified" and native.get("test") == key[2] and "results.tar" in roles
                    and roles.get("inputs.tar") == native["inputs_sha256"] and roles.get("expected.out") == native.get("baseline_sha256")):
                yield key, native, roles
            continue
        roles = pins.get("docker-retention:" + key[1], {})
        if (collection["state"] == "acknowledged" and manifest.get("version") == collection["manifest_version"]
                and manifest["data"]["state"] == "verified" and plan.get("test") == key[2]
                and job.get("state") == "completed" and job.get("id") == key[1] and "results.tar" in roles
                and roles.get("inputs.tar") == plan["input_sha256"] and roles.get("expected.out") == plan["baseline_sha256"]):
            yield key, plan, roles


def work_packet(raw, unit, stem, sources, *, master=True, baseline_workfile=None, dsl=False, capture_limit=BINARY_LIMIT,
                fresh_files=None):
    prefix = f"work/{unit}/"
    links = work_links(raw)
    entries = {name: data for name, data in archive_files(raw, links, max_bytes=capture_limit).items() if name.startswith(prefix) or name == "work/TMEnv"}
    saved_env = f"{prefix}{stem}.env"
    if saved_env not in entries:
        raise SessionError("The original Test Manager environment is unavailable")
    if fresh_files is not None:
        # Automatic replay starts from pristine staged inputs plus just the
        # retained environment and recipes. Interactive sessions keep all files.
        for name, digest in fresh_files.items():
            if name in sources or prefix + name not in entries or sha256(entries[prefix + name]) != digest:
                raise SessionError(f"Missing, conflicting or changed replay file: {name}")
        entries = {prefix + name: entries[prefix + name] for name in fresh_files}
        links.clear()
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as archive:
        modes = {item.name: item.mode & 0o777 for item in archive if item.name in entries}
    baseline_workfile = baseline_workfile or stem + ".out.master"
    entries.pop(prefix + baseline_workfile, None)
    for filename, source in sources.items():
        name = prefix + filename
        if source.link is not None:
            entries.pop(name, None)
            links[name] = source.link
        else:
            links.pop(name, None)
            entries[name] = source.data
            modes.setdefault(name, source.mode)
    entries[prefix + "opencti-replay.env"] = (
        f"export OPENCTI_DEPENDENCIES={INPUT_ROOT}/dependencies\n"
        f"export OPENCTI_INITIAL_WORK={INPUT_ROOT}/initial-work\n"
        f". ./{stem}.env\n"
    ).encode()
    records = {name: Entry(modes.get(name, 0o644), data) for name, data in entries.items()}
    records.update({name: Entry(0o777, None, link) for name, link in links.items() if name.startswith(prefix)})
    work = BytesIO(pack(records))
    if master:
        with tarfile.open(fileobj=work, mode="a") as archive:
            alias = tarfile.TarInfo(prefix + baseline_workfile)
            alias.type = tarfile.SYMTYPE
            alias.linkname = BASELINE + "/expected.out"
            archive.addfile(alias)
    phases = {}
    candidates = ((name, (name,)) for name in native_dsl.PHASES) if dsl else (
        ("compile", REPLAY_COMPILE_PHASES), ("run", ("run", "post-run")), ("compare", ("compare-out",)))
    for phase, suffixes in candidates:
        scripts = [f"{stem}.{suffix}.sh" for suffix in suffixes if prefix + f"{stem}.{suffix}.sh" in entries]
        if scripts:
            phases[phase] = scripts
    return work.getvalue(), phases


def payload(store, attempt_id, plan, roles, *, fresh_files=None):
    inputs = archive_entries(store.read_object(roles["inputs.tar"], max_bytes=BINARY_LIMIT), allow_links=True)
    baseline = store.read_object(roles["expected.out"], max_bytes=BINARY_LIMIT) if "expected.out" in roles else None
    native = "files" in plan
    if native:
        unit, stem, master = plan["unit"], plan["stem"], plan.get("baseline_path")
        staged = dict(plan["files"])
        sources = {}
        for source, destination in staged.items():
            entry = inputs[source]
            if entry.link is not None:
                target = staged[link_destination(source, entry.link)]
                entry = Entry(entry.mode, entry.data, posixpath.relpath(target, posixpath.dirname(destination) or "."))
            if entry.data is not None or fresh_files is not None:
                sources[destination] = entry
    else:
        unit, filename, source, master = test_paths(plan["test"])
        stem = Path(filename).stem
        sources = {filename: inputs[source]}
    expected = file_bytes(inputs, master) if master is not None else b""
    if baseline is not None and expected != baseline:
        raise SessionError("Original replay baseline does not match the retained input packet")
    capture_limit = plan.get("capture_limit", BINARY_LIMIT)
    raw = store.read_object(roles["results.tar"], max_bytes=capture_limit)
    dsl = plan.get("dsl")
    work, phases = work_packet(raw, unit, stem, sources, master=baseline is not None,
                               baseline_workfile=plan.get("baseline_workfile"), dsl=dsl is not None,
                               capture_limit=capture_limit, fresh_files=fresh_files)
    blobs = {}
    trees = []

    def mount(name, destination, data, read_only):
        filename = name + ".tar"
        blobs[filename] = data
        trees.append({"id": name, "destination": destination, "read_only": read_only,
                      "source": {"archive": filename, "prefix": name, "sha256": sha256(data)}})

    mount("work", OUTPUT_ROOT + "/work", work, False)
    mount("inputs", INPUT_ROOT, pack({"inputs/" + name: entry for name, entry in inputs.items()}), False)
    dependencies = {name: entry for name, entry in inputs.items() if name.startswith("dependencies/")}
    if dependencies:
        mount("dependencies", native_dsl.DEPENDENCIES if dsl else INPUT_ROOT + "/dependencies", pack(dependencies), True)
    tools = dsl["tools"] if dsl else plan.get("tools", ["/opt/open64/bin/opencc"])
    requirements = [{"role": "compiler" if not dsl else "toolchain", "path": path, "executable": True} for path in tools]
    if dsl:
        for item in dsl["oracle"]:
            path = item["path"]
            if sha256(file_bytes(inputs, path)) != item["sha256"]:
                raise SessionError("The replay oracle differs from the original DSL plan")
            requirements.append({"role": "oracle", "path": native_dsl.DEPENDENCIES + "/" + path.removeprefix("dependencies/"), "sha256": item["sha256"]})
    if baseline is not None:
        mount("baseline", BASELINE, pack({"baseline/expected.out": Entry(0o444, baseline)}), True)
        requirements.append({"role": "baseline", "path": BASELINE + "/expected.out", "sha256": sha256(baseline)})
    spec = {
        "schema": "cti-session/v1", "attempt_id": attempt_id, "platform": plan["platform"],
        "image": {"id": plan["image_id"]}, "trees": trees, "work_tree": "work",
        "test_directory": unit, "environment": "opencti-replay.env", "phases": phases,
        "capture_profile": "phase4-open64-dsl" if dsl else "phase3-native" if native else "phase2-local", "capture_files": roles,
        "requirements": requirements,
    }
    if "resources" in plan:
        spec["resources"] = {**plan["resources"], "platform": plan["platform"]}
    return spec, bundle_bytes("opencti.session-bundle/v1", {"attempt_id": attempt_id},
                              {**blobs, "session.json": document(spec)})


class Replay:
    def __init__(self, store, session_state):
        self.store = store
        self.session_state = session_state

    def bundle(self, identifier, source, *, fresh_files=None):
        try:
            return payload(self.store, identifier, source[1], source[2], fresh_files=fresh_files)
        except (KeyError, OSError, ValueError, SessionError, tarfile.TarError) as exc:
            raise APIError(HTTPStatus.CONFLICT, "replay_unavailable", str(exc)) from exc

    def download(self, identifier, source):
        _, data = self.bundle(identifier, source)
        return Payload(data, "application/zip",
                       headers=(("Content-Disposition", 'attachment; filename="opencti-session.zip"'),))

    def prepare_session(self, data):
        try:
            engine = Sessions(self.session_state)
            receipt = engine.prepare(SimpleNamespace(bundle=data, capture=None, spec=None, test=None,
                                                     image_archive=None, inspection_only=False))
            return engine, receipt
        except (OSError, ValueError, SessionError, KeyError, subprocess.SubprocessError) as exc:
            raise APIError(HTTPStatus.CONFLICT, "session_unavailable", str(exc)) from exc

    def launch(self, identifier, source, *, open_terminal=False):
        if self.session_state is None:
            raise APIError(HTTPStatus.CONFLICT, "session_unavailable", "Enable local Docker to open a browser session")
        spec, data = self.bundle(identifier, source)
        engine, receipt = self.prepare_session(data)
        session = receipt["session_id"]
        try:
            digest = sha256(data)
            record = row("session", [*source[0], session], {
                "capsule": "cti-session/v1", "bundle_sha256": digest, "image_id": spec["image"]["id"],
            }, [digest])
            self.store.commit("docker-session:" + session, [record], {digest: data})
        except (OSError, StoreError, sqlite3.Error) as exc:
            # Check the journal before rolling back a creation that might already be committed.
            try:
                committed = record in self.store.records()
                if not committed:
                    engine.remove(session, quiet=True)
            except (OSError, StoreError, SessionError, sqlite3.Error, subprocess.SubprocessError) as recovery:
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_unavailable",
                               f"Session {session} requires local reconciliation") from recovery
            if not committed:
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "store_unavailable", "Could not acknowledge the session reference") from exc
        command = shlex.join([str(ROOT / "tools/cti-session"), "--state-dir", str(self.session_state), "attach", session])
        terminal_opened = False
        if open_terminal and sys.platform == "darwin":
            try:
                result = subprocess.run(["/usr/bin/osascript", "-e", TERMINAL_SCRIPT, command],
                                        capture_output=True, timeout=12)
                terminal_opened = result.returncode == 0
            except (OSError, subprocess.SubprocessError):
                # The committed session and the attach command can still be used.
                pass
        return {**receipt, "attempt_id": identifier, "bundle_sha256": digest,
                "attach_command": command, "terminal_opened": terminal_opened}
