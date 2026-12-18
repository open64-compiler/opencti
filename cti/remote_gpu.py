"""Pin, submit, recover, and replay OpenCTI H20 attempts through Slurm."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import time
import uuid

from .backends import h20_worker as worker
from .records import StoreError, identity
from .ingest import Batch, row
from .store import Store, atomic_write, canonical, sha256
from tools.cti_reservation.cli import ssh_request
from tools.cti_reservation.protocol import NAME, REQUEST, validate_request

CAMPAIGN = "native-remote-h20"
SOURCE = Path(worker.__file__)
COMPLETE = {"passed", "failed"}
GATEWAY_STATES = {"submitting", "queued", "running", "finishing",
                  "completed", "failed", "cancelled", "timed_out"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TransportError(RuntimeError):
    """The remote state could not be confirmed."""


class SshBackend:
    def __init__(self, host):
        self.host = host

    def request(self, request):
        try:
            return ssh_request(self.host, request)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise TransportError(str(exc)) from exc

    def transfer(self, plan, action, *args, data=b""):
        command = shlex.join(["python3", "-c", SOURCE.read_text(), action,
                              plan["staging"], plan["reservation_id"], *args])
        try:
            process = subprocess.run(
                ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                 "-o", "ConnectTimeout=10", "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
                 "--", self.host, command], input=data, capture_output=True, timeout=45,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise TransportError(str(exc)) from exc
        if process.returncode:
            raise TransportError(process.stderr.decode(errors="replace").strip()[-700:])
        return process.stdout


def absolute(value):
    path = PurePosixPath(value)
    if (not path.is_absolute() or path == PurePosixPath("/") or str(path) != value
            or ".." in path.parts or any(ord(char) < 32 for char in value)):
        raise ValueError("use a canonical absolute H20 path")
    return value


def check_baseline_inputs(baselines, inputs):
    names = [worker.logical(name) for name in baselines]
    if len(set(names)) != len(names) or not set(names) <= set(inputs):
        raise ValueError("H20 baseline inputs must be distinct and included in the declared inputs")
    return names


def make_packet(source, inputs, entry, argv, artifacts, nvcc, *,
                compiler_flags=None, expected_node=None, baseline_inputs=(), workstation=None):
    if not 1 <= len(inputs) <= 128 or len(set(inputs)) != len(inputs):
        raise ValueError("select 1–128 distinct input files")
    if len(argv) > 32 or any(len(arg) > 1024 or "\0" in arg for arg in argv):
        raise ValueError("too many or invalid launcher arguments")
    artifacts = sorted(set(worker.logical(name) for name in artifacts))
    reserved = {"compare.results", "gpu.json", "result.json", "reservation.json",
                "remote-plan.json", "remote-manifest.json", "stdout.log", "stderr.log"}
    if (len(artifacts) > 32 or entry not in inputs or "compare.results" in inputs
            or set(artifacts) & (set(inputs) | reserved)):
        raise ValueError("declare the entry and separate fresh output artifacts")
    baselines = check_baseline_inputs(baseline_inputs, inputs)
    source = source.resolve(strict=True)
    files, required, size = {}, {}, 0
    for name in inputs:
        path = worker.within(source, name)
        raw = worker.read(path)
        size += len(raw)
        if size > worker.LIMIT:
            raise ValueError("input files exceed the packet size limit")
        executable = bool(path.stat().st_mode & 0o100)
        files[name] = {"data": base64.b64encode(raw).decode(), "executable": executable}
        if baselines:
            required[name] = {"sha256": sha256(raw), "executable": executable}
    if not files[entry]["executable"]:
        raise ValueError("the selected launcher must be executable")
    settings = {"entry": entry, "argv": argv, "artifacts": artifacts, "gpu_count": worker.PROFILE["gpu_count"],
                "nvcc": absolute(nvcc), "target": worker.PROFILE["target"]}
    if workstation is not None:
        worker.check_workstation(workstation)
        settings.update(workstation=workstation, gpu_count=1, target=workstation["target"])
    if compiler_flags is not None:
        settings["compiler_flags"] = worker.checked_compiler_flags(compiler_flags)
    if expected_node is not None:
        if not NAME.fullmatch(expected_node):
            raise ValueError("expected a configured Slurm node name")
        settings["expected_node"] = expected_node
    packet = {"schema": worker.PACKET, "files": files, "settings": settings}
    if baselines:
        packet["replay"] = {"baselines": sorted(baselines), "required": required}
    raw = canonical(packet)
    if len(raw) > worker.LIMIT:
        raise ValueError("encoded packet exceeds the 2 MiB size limit")
    return raw


def replay_packet_problems(raw):
    """Report every unavailable file in the capture-time replay inventory."""
    try:
        packet = json.loads(raw)
    except ValueError:
        return ["Invalid retained H20 input packet"]
    if not isinstance(packet, dict) or packet.get("schema") != worker.PACKET:
        return ["Invalid retained H20 input packet"]
    declaration = packet.get("replay")
    if declaration is None:
        return ["H20 replay requires an original baseline declaration captured with the run"]
    if not isinstance(declaration, dict) or set(declaration) != {"baselines", "required"}:
        return ["Invalid retained H20 replay input declaration"]
    baselines, required = declaration["baselines"], declaration["required"]
    files, settings = packet.get("files"), packet.get("settings")
    if (not isinstance(baselines, list) or not baselines or not isinstance(required, dict)
            or not 1 <= len(required) <= 128 or not isinstance(files, dict) or not isinstance(settings, dict)):
        return ["Invalid retained H20 replay input inventory"]
    try:
        check_baseline_inputs(baselines, required)
        for name in required:
            worker.logical(name)
    except ValueError as exc:
        return [str(exc)]
    problems = []
    for name in sorted(required):
        role = "baseline" if name in baselines else "required input"
        if name not in files:
            problems.append(f"Retained H20 packet is missing {role}: {name}")
            continue
        item, expected = files[name], required[name]
        if (not isinstance(item, dict) or set(item) != {"data", "executable"}
                or not isinstance(expected, dict) or set(expected) != {"sha256", "executable"}
                or not isinstance(item["data"], str) or type(item["executable"]) is not bool
                or type(expected["executable"]) is not bool):
            problems.append(f"Retained H20 packet has invalid metadata for {role}: {name}")
            continue
        try:
            data = base64.b64decode(item["data"], validate=True)
        except ValueError:
            problems.append(f"Retained H20 packet has invalid bytes for {role}: {name}")
            continue
        if sha256(data) != expected["sha256"] or item["executable"] != expected["executable"]:
            problems.append(f"Retained H20 packet failed integrity verification for {role}: {name}")
    entry = settings.get("entry")
    if not problems and (set(files) != set(required) or not isinstance(entry, str)
                         or entry not in required or not required[entry]["executable"]):
        problems.append("Retained H20 packet differs from its required inputs or executable launcher")
    return problems


def verify_replay_packet(raw):
    problems = replay_packet_problems(raw)
    if problems:
        raise ValueError(". ".join(problems))


@contextmanager
def exclusive(store):
    with (store.root / ".remote-gpu.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def revise(record, **changes):
    return {**record, "version": record["version"] + 1, "data": {**record["data"], **changes}}


def lookup(records, kind, key):
    return next((item for item in reversed(records) if item["kind"] == kind and item["key"] == key), None)


def fetch_artifact(backend, plan, cache, name, spec):
    digest, size = spec["sha256"], spec["size"]
    path = cache / digest
    try:
        raw = worker.read(path, worker.ARTIFACT_LIMIT)
        if len(raw) == size and sha256(raw) == digest:
            return raw
        path.unlink()
    except FileNotFoundError:
        pass
    if size <= worker.FILE_LIMIT:
        raw = backend.transfer(plan, "fetch", name, digest)
        parts = []
    else:
        parts = []
        for start in range(0, size, worker.CHUNK_SIZE):
            length = min(worker.CHUNK_SIZE, size - start)
            part = cache / f"{digest}.{start}"
            try:
                data = worker.read(part, worker.CHUNK_SIZE)
            except FileNotFoundError:
                data = b""
            if len(data) != length:
                data = backend.transfer(plan, "fetch-range", name, digest, str(start), str(length))
                if len(data) != length:
                    raise TransportError("Remote artifact range has the wrong length")
                atomic_write(part, data)
            parts.append(part)
        raw = b"".join(worker.read(part, worker.CHUNK_SIZE) for part in parts)
    if sha256(raw) != digest or len(raw) != size:
        for part in parts:
            part.unlink(missing_ok=True)
        raise TransportError("collected artifact does not match its manifest")
    atomic_write(path, raw)
    for part in parts:
        part.unlink(missing_ok=True)
    return raw


class RemoteGpu:
    def __init__(self, store, backend_factory=SshBackend):
        self.store = store
        self.backend_factory = backend_factory

    def _prepare(self, key, raw, launcher, route, replay_of):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
            raise ValueError("expected a run key of up to 64 letters, digits, underscores or hyphens")
        if not NAME.fullmatch(route["profile"]) or not 1 <= route["minutes"] <= 30:
            raise ValueError("expected a valid profile and a wall time of 1–30 minutes")
        absolute(route["staging"])
        facts = {"schema": "opencti.remote-gpu-plan/v1", **route, "packet_sha256": sha256(raw),
                 "launcher_sha256": sha256(launcher), "replay_of": replay_of}
        records = self.store.records()
        previous = lookup(records, "run", [CAMPAIGN, key])
        if previous:
            plan = previous["data"]["remote_plan"]
            if facts != {k: v for k, v in plan.items() if k not in {"reservation_id", "replay_inventory"}}:
                raise ValueError("this run key already pins different inputs or routing")
            return plan
        plan = {**facts, "reservation_id": str(uuid.uuid4())}
        if not replay_packet_problems(raw):
            inventory = json.loads(raw)["replay"]
            plan["replay_inventory"] = {"baselines": inventory["baselines"], "required": sorted(inventory["required"])}
        batch = Batch()
        digests = [batch.data(data) for data in (raw, launcher)]
        if lookup(records, "campaign", [CAMPAIGN]) is None:
            batch.add("campaign", [CAMPAIGN], {"label": "Remote OpenCTI H20", "group": "remote-gpu"})
        test = route.get("test", "CUDA/H20")
        batch.add("test", [CAMPAIGN, test], {"label": test if "test" in route else "H20 test"})
        details = {"test_groups": [route["group"]], "compiler": route["compiler"], "options": route["options"],
                   "target_machine": route["machine"], "target_id": route["machine_id"]} if "test" in route else {}
        started = datetime.now(timezone.utc).isoformat() if details else now()
        batch.add("run", [CAMPAIGN, key], {"label": test if details else key, "state": "planned", "totals": None,
                                        "started_at": started, "remote_plan": plan, **details}, digests)
        batch.add("attempt", [CAMPAIGN, key, test, "original"], {
            "label": test if details else key, "status": "planned", "category": "planned", "target": worker.PROFILE["target"],
            "test_scope": "remote GPU correctness", "preservation": "pending", "harness": "registered-script",
            "remote_status": {"connection": "not contacted", "collection": "pending"},
        })
        self.store.commit("remote-prepare:" + key, batch.records, batch.objects)
        return plan

    def prepare(self, key, raw, route):
        with exclusive(self.store):
            return self._prepare(key, raw, SOURCE.read_bytes(), route, None)

    def records_for(self, key):
        records = self.store.records()
        run = lookup(records, "run", [CAMPAIGN, key])
        if run is None:
            raise ValueError("unknown remote run key")
        plan = run["data"]["remote_plan"]
        attempt = lookup(records, "attempt", [CAMPAIGN, key, plan.get("test", "CUDA/H20"), "original"])
        return run, attempt, plan

    def failed_replay(self, identifier):
        # The journal verifies metadata without opening every artifact. This
        # allows a read-only diagnosis when the input packet itself is missing.
        with self.store.locked():
            _, history = self.store.history()
        records = [record for transaction, _ in history for record in transaction["records"]]
        attempt = next((record for record in reversed(records) if record["kind"] == "attempt"
                        and record["key"][0] == CAMPAIGN and identity("attempt", record["key"]) == identifier), None)
        if not attempt or attempt["data"]["status"] != "failed":
            return None
        run = lookup(records, "run", attempt["key"][:2])
        return attempt, run["data"]["remote_plan"]

    def replay_diagnostics(self, attempt, plan):
        problems = []
        if attempt["data"]["remote_status"]["collection"] != "acknowledged":
            problems.append("The original attempt still needs verified evidence collection")
        try:
            self.store.read_object(plan["launcher_sha256"], worker.FILE_LIMIT)
        except StoreError:
            problems.append("The saved H20 worker launcher is missing or corrupt")
        try:
            raw = self.store.read_object(plan["packet_sha256"], worker.LIMIT)
        except StoreError:
            problems.append("The saved H20 input packet is missing or corrupt")
            inventory = plan.get("replay_inventory")
            if inventory:
                baselines = set(inventory["baselines"])
                for name in inventory["required"]:
                    role = "baseline" if name in baselines else "required input"
                    problems.append(f"Unavailable {role}: {name}")
            return problems, None
        problems.extend(replay_packet_problems(raw))
        return problems, None if problems else json.loads(raw)["settings"]

    def replay_payload(self, plan):
        raw = self.store.read_object(plan["packet_sha256"], worker.LIMIT)
        verify_replay_packet(raw)
        launcher = self.store.read_object(plan["launcher_sha256"], worker.FILE_LIMIT)
        return raw, launcher

    def replay(self, original, key, host=None, profile=None, staging=None):
        with exclusive(self.store):
            _, attempt, plan = self.records_for(original)
            if attempt["data"]["remote_status"]["collection"] != "acknowledged":
                raise ValueError("replay requires verified retained evidence")
            routing_fields = ("host", "profile", "staging", "minutes", "test", "group", "compiler", "options", "comparison", "machine", "machine_id")
            route = {name: plan[name] for name in routing_fields if name in plan}
            route.update({name: value for name, value in
                          {"host": host, "profile": profile, "staging": staging}.items() if value is not None})
            if "comparison" in route and any(route[name] != plan[name] for name in ("host", "profile")):
                route["comparison"] = sha256(canonical([route["comparison"], route["host"], route["profile"]]))
            raw, launcher = self.replay_payload(plan)
            return self._prepare(key, raw, launcher, route, original)

    def summary(self, run, attempt, plan):
        return {"run_id": identity("run", run["key"]), "attempt_id": identity("attempt", attempt["key"]),
                "run_key": run["key"][1], "reservation_id": plan["reservation_id"],
                "replay_of": plan["replay_of"], "verdict": attempt["data"]["status"],
                "tag": attempt["data"].get("raw_tag"), **attempt["data"]["remote_status"]}

    def status(self, key):
        return self.summary(*self.records_for(key))

    def update_connection(self, attempt, connection):
        remote = attempt["data"]["remote_status"]
        if remote["connection"] != connection:
            item = revise(attempt, remote_status={**remote, "connection": connection})
            self.store.commit(f"remote-contact:{attempt['key'][1]}:{item['version']}", [item])
            return item
        return attempt

    def record(self, attempt, snapshot):
        remote = attempt["data"]["remote_status"]
        before = remote.get("reservation") or {}
        fields = ("state", "allocation", "cancel_requested", "slurm")
        changed = [snapshot[field] for field in fields] != [before.get(field) for field in fields]
        status = {**remote, "connection": "connected", "reservation": snapshot, "last_contact": now()}
        if not changed and status == remote:
            return attempt
        item = revise(attempt, remote_status=status)
        records = [item]
        if changed:
            sequence = remote.get("events", 0) + 1
            status["events"] = sequence
            records.append(row("event", [*attempt["key"], f"remote.{sequence}"], {
                "sequence": sequence, "scheduler_state": snapshot["state"], "reservation": snapshot,
            }))
        self.store.commit(f"remote-observe:{attempt['key'][1]}:{item['version']}", records)
        return item

    def request(self, backend, plan, operation):
        work = PurePosixPath(plan["staging"]) / ("phase5-" + plan["reservation_id"])
        request = {"schema": REQUEST, "operation": operation, "profile": plan["profile"],
                   "reservation_id": plan["reservation_id"]}
        if operation == "submit":
            request["job"] = {"argv": [str(work / "worker.py"), plan["packet_sha256"]],
                              "work_dir": str(work), "time_minutes": plan["minutes"]}
        reply = backend.request(validate_request(request))
        if not reply["ok"]:
            error = reply["error"]
            if error["code"] == "not_found" and operation == "get":
                return None
            raise ValueError(f"reservation gateway: {error['code']}: {error['message']}")
        snapshot = reply["reservation"]
        if (snapshot["reservation_id"] != plan["reservation_id"] or snapshot["profile"] != plan["profile"]
                or snapshot["state"] not in GATEWAY_STATES
                or snapshot["allocation"] not in {"unconfirmed", "held", "released"}):
            raise TransportError("reservation response does not match the saved plan")
        return snapshot

    def _collect(self, backend, run, attempt, plan, snapshot):
        packet = json.loads(self.store.read_object(plan["packet_sha256"], worker.LIMIT))
        slurm = snapshot.get("slurm") or {}
        job = slurm.get("job_id")
        names = {}
        if job:
            if not isinstance(job, str) or not re.fullmatch(r"[1-9][0-9]*", job):
                raise TransportError("invalid bound Slurm job identity")
            names.update({f"slurm-{job}.out": "stdout.log", f"slurm-{job}.err": "stderr.log"})
        for name in ("gpu.json", "result.json", "payload/compare.results",
                     *("payload/" + name for name in packet["settings"]["artifacts"])):
            names[name] = name.removeprefix("payload/")
        if len(set(names.values())) != len(names):
            raise ValueError("user artifact conflicts with a reserved evidence filename")
        raw_manifest = backend.transfer(plan, "manifest", json.dumps(list(names)))
        try:
            manifest = json.loads(raw_manifest)["files"]
            if set(manifest) != set(names):
                raise ValueError("unexpected collection members")
            available = [spec for spec in manifest.values() if spec is not None]
            if (any(not isinstance(spec, dict) or set(spec) != {"size", "sha256"}
                    or type(spec["size"]) is not int or not 0 <= spec["size"] <= worker.ARTIFACT_LIMIT
                    or not worker.DIGEST.fullmatch(spec["sha256"]) for spec in available)
                    or sum(spec["size"] for spec in available) > worker.COLLECTION_LIMIT):
                raise ValueError("invalid artifact lengths or digests")
        except (KeyError, TypeError, ValueError) as exc:
            raise TransportError("invalid remote collection manifest") from exc

        cache = self.store.root / "remote-transfer" / plan["reservation_id"]
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        files = {}
        for remote_name, spec in manifest.items():
            if spec is None:
                continue
            files[names[remote_name]] = fetch_artifact(backend, plan, cache, remote_name, spec)

        state = snapshot["state"]
        expected = {"stdout.log", "stderr.log"} if job else set()
        if state == "completed":
            expected.update(("gpu.json", "result.json", "compare.results"))
        if state == "completed" or "result.json" in files:
            expected.update(packet["settings"]["artifacts"])
        try:
            observation = json.loads(files["result.json"]) if "result.json" in files else {}
            gpu = json.loads(files["gpu.json"]) if "gpu.json" in files else {}
            for name, info in (("result.json", observation), ("gpu.json", gpu)):
                if name in files and info["inputs_sha256"] != plan["packet_sha256"]:
                    raise ValueError("unexpected input digest")
            expected_node = packet["settings"].get("expected_node")
            if gpu and (gpu["slurm_job"] != job or gpu["target"] != packet["settings"]["target"]
                        or (expected_node and gpu.get("node") != expected_node)):
                raise ValueError("unexpected job or target")
            if observation and (observation["verdict"] not in COMPLETE | {"incomplete"}
                                or type(observation["returncode"]) is not int
                                or not isinstance(observation["tag"], str)):
                raise ValueError("invalid result observations")
        except (KeyError, TypeError, ValueError) as exc:
            raise TransportError("collected evidence does not match the pinned attempt") from exc

        missing = expected - files.keys()
        invalid_comparison = ((state == "completed" and (observation.get("verdict") != "passed"
                               or observation.get("returncode") != 0 or slurm.get("exit_code") != 0
                               or files.get("compare.results") != b""))
                              or (observation.get("tag") == "DiffPgmOut" and not files.get("compare.results")))
        if missing or invalid_comparison:
            # Keep any verified bytes in the transfer cache and leave collection retryable.
            return self.collection_pending(attempt, sorted(missing or {"verified-success-evidence"}))
        if state == "completed":
            verdict, tag = "passed", "SuccessExec"
        elif state == "failed" and observation.get("verdict") == "failed":
            verdict, tag = "failed", observation["tag"]
        elif state in {"cancelled", "timed_out"}:
            verdict, tag = state, "RemoteCancelled" if state == "cancelled" else "RemoteDeadline"
        else:
            verdict, tag = "incomplete", observation.get("tag") or "RemoteWorkerFailed"

        batch = Batch()
        key = run["key"][1]
        files["reservation.json"] = canonical(snapshot)
        files["remote-plan.json"] = canonical(plan)
        files["remote-manifest.json"] = canonical(manifest)
        if gpu:
            batch.add("phase", [*attempt["key"], "H20 allocation"], {
                "phase": "H20 allocation", "order": 1, "outcome": "passed", "recipe": "GPU and CUDA capability check"})
        if observation:
            batch.add("phase", [*attempt["key"], "H20 workload"], {
                "phase": "H20 workload", "order": 2, "outcome": verdict,
                "failure_returncode": observation["returncode"], "recipe": packet["settings"]["entry"]})
        batch.artifact(attempt["key"], files)
        batch.add("collection", attempt["key"], {"state": "acknowledged", "manifest_version": 1})
        remote = {**attempt["data"]["remote_status"], "collection": "acknowledged",
                  "remote_ack": "pending", "missing": [],
                  "manifest_sha256": sha256(files["remote-manifest.json"])}
        batch.records += [
            revise(attempt, status=verdict, category=verdict, raw_tag=tag, remote_status=remote,
                   preservation="verified remote evidence", launcher_returncode=slurm.get("exit_code")),
            revise(run, state="completed" if verdict in COMPLETE else "incomplete",
                   totals=([1, int(verdict == "passed"), int(verdict == "failed")] if verdict in COMPLETE else None),
                   log_digest=batch.data(files["stdout.log"]) if "stdout.log" in files else None),
        ]
        self.store.commit("remote-collect:" + key, batch.records, batch.objects)
        return batch.records[-2]

    def collection_pending(self, attempt, missing):
        remote = attempt["data"]["remote_status"]
        if remote.get("missing") == missing:
            return attempt
        item = revise(attempt, status="incomplete", category="incomplete", raw_tag="UnverifiedCollection",
                      remote_status={**remote, "missing": missing})
        self.store.commit(f"remote-missing:{attempt['key'][1]}:{item['version']}", [item])
        return item

    def _ack(self, backend, attempt, plan):
        remote = attempt["data"]["remote_status"]
        if remote["remote_ack"] == "acknowledged":
            return
        backend.transfer(plan, "ack", remote["manifest_sha256"])
        item = revise(attempt, remote_status={**remote, "remote_ack": "acknowledged", "connection": "connected"})
        self.store.commit("remote-ack:" + attempt["key"][1], [item])

    def advance(self, key, operation):
        with exclusive(self.store):
            run, attempt, plan = self.records_for(key)
            remote = attempt["data"]["remote_status"]
            # Recheck before contacting the gateway with a new replay. Use the
            # verified bytes for staging, and leave reconciliation of existing jobs intact.
            replay = (self.replay_payload(plan) if operation == "submit" and plan["replay_of"]
                      and not (remote.get("submission_started") or remote.get("reservation")) else None)
            backend = self.backend_factory(plan["host"])
            try:
                if remote["collection"] == "acknowledged":
                    self._ack(backend, attempt, plan)
                else:
                    snapshot = self.request(backend, plan, "get")
                    if snapshot is None and (remote.get("submission_started") or remote.get("reservation")):
                        raise TransportError("saved reservation is absent from the remote journal; submission outcome is unknown")
                    if snapshot is None and operation == "submit":
                        inputs, launcher = replay if replay is not None else (
                            self.store.read_object(plan["packet_sha256"], worker.LIMIT),
                            self.store.read_object(plan["launcher_sha256"]),
                        )
                        backend.transfer(plan, "stage", plan["packet_sha256"], base64.b64encode(launcher).decode(),
                                         data=inputs)
                        intent = revise(attempt, remote_status={**remote, "submission_started": True})
                        self.store.commit("remote-submit-intent:" + key, [intent])
                        attempt = intent
                        snapshot = self.request(backend, plan, "submit")
                    elif snapshot is None:
                        if operation == "cancel":
                            raise ValueError("no remote reservation exists to cancel")
                        return self.summary(run, attempt, plan)
                    if operation == "cancel" and snapshot["allocation"] != "released":
                        snapshot = self.request(backend, plan, "cancel")
                    attempt = self.record(attempt, snapshot)
                    if run["data"]["state"] == "planned":
                        run = revise(run, state="running")
                        self.store.commit("remote-start:" + key, [run])
                    if snapshot["allocation"] == "released":
                        attempt = self._collect(backend, run, attempt, plan, snapshot)
                        if attempt["data"]["remote_status"]["collection"] == "acknowledged":
                            self._ack(backend, attempt, plan)
            except TransportError as exc:
                _, attempt, _ = self.records_for(key)
                self.update_connection(attempt, "unknown")
                print(str(exc), file=sys.stderr, flush=True)
            return self.status(key)

    def cleanup(self, key):
        with exclusive(self.store):
            _, attempt, plan = self.records_for(key)
            remote = attempt["data"]["remote_status"]
            if remote.get("remote_ack") != "acknowledged":
                raise ValueError("remote cleanup requires verified local collection and a remote acknowledgement")
            if not remote.get("cleaned"):
                self.backend_factory(plan["host"]).transfer(plan, "cleanup", remote["manifest_sha256"])
                item = revise(attempt, remote_status={**remote, "cleaned": True})
                self.store.commit("remote-cleanup:" + key, [item])
            return self.status(key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    prepare = actions.add_parser("prepare", help="Pin sources and a fresh reservation ID without connecting")
    prepare.add_argument("key")
    prepare.add_argument("--host", required=True)
    prepare.add_argument("--profile", required=True)
    prepare.add_argument("--staging", required=True)
    prepare.add_argument("--minutes", type=int, default=5)
    prepare.add_argument("--nvcc", default="/usr/local/cuda/bin/nvcc")
    prepare.add_argument("--source", type=Path, required=True)
    prepare.add_argument("--entry", required=True)
    prepare.add_argument("--input", action="append", default=[])
    prepare.add_argument("--baseline-input", action="append", default=[],
                         help="Declare a captured entry or --input as part of the original comparison baseline")
    prepare.add_argument("--arg", action="append", default=[])
    prepare.add_argument("--artifact", action="append", default=[])
    for action in ("submit", "poll", "wait", "cancel", "status", "cleanup"):
        command = actions.add_parser(action)
        command.add_argument("key")
        if action == "wait":
            command.add_argument("--timeout", type=int, default=900)
    replay = actions.add_parser("replay", help="Prepare a new reservation from retained inputs")
    replay.add_argument("original")
    replay.add_argument("key")
    for field in ("host", "profile", "staging"):
        replay.add_argument("--" + field)
    args = parser.parse_args()
    try:
        state = args.state_dir.expanduser().resolve()
        store = Store(state) if state.exists() or args.action != "prepare" else Store.create(state)
        service = RemoteGpu(store)
        if args.action == "prepare":
            source = make_packet(args.source, [args.entry, *args.input], args.entry, args.arg, args.artifact,
                                 args.nvcc, baseline_inputs=args.baseline_input)
            service.prepare(args.key, source, {name: getattr(args, name) for name in
                                               ("host", "profile", "staging", "minutes")})
        elif args.action == "replay":
            service.replay(args.original, args.key, args.host, args.profile, args.staging)
        elif args.action == "cleanup":
            service.cleanup(args.key)
        elif args.action in {"submit", "poll", "cancel"}:
            service.advance(args.key, args.action)
        elif args.action == "wait":
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                status = service.advance(args.key, "poll")
                if status.get("remote_ack") == "acknowledged":
                    break
                time.sleep(4)
            else:
                print(json.dumps(service.status(args.key), indent=2))
                return 2
        final = service.status(args.key)
        print(json.dumps(final, indent=2))
        if args.action == "wait":
            return 0 if final["verdict"] == "passed" else 1 if final["verdict"] == "failed" else 2
        if args.action in {"submit", "poll", "cancel"} and final["connection"] == "unknown":
            return 2
        return 0
    except (OSError, ValueError, TransportError, KeyboardInterrupt) as exc:
        print(f"Remote GPU: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
