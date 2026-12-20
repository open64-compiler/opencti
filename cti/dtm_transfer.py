"""Stage one pinned unit over private pipes and verify the evidence on the controller."""
import json
import os

from .dtm_mailbox import Mailbox
from .dtm_pause import PAUSE_SECONDS, boundary
from .dtm_pools import check, save
from .ingest import BINARY_LIMIT
from .native_harness import NativeHarness, WORKER_SOURCE, get_run, latest, observation, update
from .records import identity
from .snapshots import read_regular
from .store import atomic_write, canonical, sha256


class UnitTransfer(NativeHarness):
    managed_transfer = True

    def __init__(self, store, plan, directory, pipes, cancelled):
        super().__init__(store, plan)
        self.directory = directory
        self.bound = json.loads(read_regular(directory / "allocation.json"))
        self.binding = sha256(canonical(self.bound))
        self.cancelled = cancelled
        self.mailbox = pipes if isinstance(pipes, Mailbox) else None
        if self.mailbox:
            self.mailbox.validate(self.bound)
        else:
            self.source = os.fdopen(pipes[0], "rb", closefd=False)
            self.target = os.fdopen(pipes[1], "wb", closefd=False)
        self.resuming = bool(self.mailbox and self.mailbox.collect_only)
        self.transfers = []
        self.pause_budget = PAUSE_SECONDS
        self.offline = self.bound.get("offline_seconds", 0)

    def case_recipes(self):
        for test, recipe in super().case_recipes():
            if "process" in self.bound:
                # Resolve the adapter's container workspace into this assignment's private root.
                root = "/tmp/opencti-dtm-" + self.bound["process"] + "/case"
                def relocate(value):
                    return value.replace("/tmp/opencti/input", root + "/input").replace("/tmp/opencti/output", root + "/output")
                recipe["environment"] = {key: relocate(value) for key, value in recipe["environment"].items()}
                for phase in recipe["phases"]:
                    phase["argv"] = [[relocate(arg) for arg in command] for command in phase["argv"]]
            yield test, recipe

    def stage_batch(self, run_key, task, host):
        """One atomic request lets the worker run all cases without another round trip."""
        check(self.mailbox is not None, "Offline execution requires a detached worker")
        run = get_run(self.store.records(), run_key)
        check(self.resuming or run["data"]["state"] == "planned", "Refusing to redispatch a started unit")
        frames = [self.frame("unit", self.packet, identity=task, host=host, offline_seconds=self.offline)]
        for test, recipe in self.case_recipes():
            case = identity("attempt", [*run["key"], test["id"], "original"])
            frames.append(self.frame("case", canonical(recipe), case=case, driver=test.get("driver", "regression"),
                                     timeout=self.worker.limits["timeout_seconds"]))
        frames.append(self.frame("end"))
        check(sum(map(len, frames)) <= 16 * 1024 * 1024, "Offline unit exceeds the 16 MiB staging limit")
        self.staged = [sha256(frame) for frame in frames[:0:-1]]
        self.mailbox.offline_seconds = self.offline
        self.mailbox.cancelled = self.cancelled
        self.mailbox.expected_engine = self.bound["engine"]
        self.mailbox.send(b"".join(frames))

    def frame(self, kind, data=b"", **fields):
        header = dict(kind=kind, size=len(data), digest=sha256(data), binding=self.binding, **fields)
        return canonical(header) + b"\n" + data

    def send(self, kind, data=b"", **fields):
        frame = self.frame(kind, data, **fields)
        if self.offline:
            check(self.staged and self.staged.pop() == sha256(frame), "Staged case differs from plan")
            return
        if self.mailbox:
            self.mailbox.send(frame)
            return
        self.target.write(frame)
        self.target.flush()

    def receive(self, case=None):
        if self.mailbox:
            header, data = self.mailbox.receive(max(self.capture_limit, BINARY_LIMIT))
        else:
            header = json.loads(self.source.readline(65536))
        check(header["binding"] == self.binding and header.get("case") == case, "Mismatched worker response")
        size = header["size"]
        check(type(size) is int and 0 <= size <= max(self.capture_limit, BINARY_LIMIT), "Invalid worker frame")
        if not self.mailbox:
            data = self.source.read(size)
        check(len(data) == size and sha256(data) == header["digest"], "Corrupt worker frame")
        return header, data

    def run(self, run_key):
        host, task = self.bound["machine"], self.bound["identity"]
        check(task.split(":", 2)[2] == self.plan["units"][0] and self.bound["image"] == self.plan["image_id"]
              and self.bound.get("linux_toolchain") == self.plan.get("linux_toolchain")
              and ("linux_toolchain" not in self.plan or self.bound.get("compiler", "/usr/bin/gcc")
                   == self.worker.compiler)
              and self.bound["program"] == sha256(WORKER_SOURCE.read_bytes()), "Invalid worker binding")
        if self.offline:
            self.stage_batch(run_key, task, host)
        else:
            self.send("unit", self.packet, identity=task, host=host)
        header, _ = self.receive()
        check(header["kind"] == "accepted" and header["packet"] == self.plan["inputs_sha256"]
              and header["host"] == host and header["identity"] == task, "Staging acknowledgement mismatch")
        result = super().run(run_key)
        self.send("end")
        header, _ = self.receive()
        check(header["kind"] == "finished", "Missing worker completion")
        manifest = {"binding": self.binding, "input": self.plan["inputs_sha256"], "cases": self.transfers}
        if self.mailbox:
            if self.offline:
                check(not self.staged, "Incomplete offline unit")
            manifest["reconnects"] = self.mailbox.reconnects
        save(self.directory / "transfer.json", manifest)
        return {**result, "transfer_sha256": sha256(canonical(manifest))}

    def attempt(self, key, recipe, harness):
        case = identity("attempt", key)
        attempt = latest(self.store.records(), "attempt", key)
        status = attempt["data"]["status"]
        check(status == "planned" or self.resuming, "Refusing to redispatch an existing attempt")
        if self.transfers and not self.offline and self.pause_budget and not self.cancelled():
            self.pause_budget = boundary(self.directory, self.binding, len(self.transfers),
                                         self.pause_budget, self.cancelled)
        if (not self.pause_budget or self.cancelled()) and not self.offline:
            self.install(attempt, {"verdict": "cancelled", "phases": [], "tag": "Cancelled"}, {}, None, recipe, harness)
            return
        raw = canonical(recipe)
        digest = sha256(raw)
        phases = [phase["name"] for phase in recipe["phases"] if phase["argv"]]
        dispatch = {"engine": self.bound["engine"], "scope": self.scope, "container_id": self.bound.get("container"),
                    "recipe_sha256": digest, "program_sha256": self.bound["program"]}
        if "process" in self.bound:
            dispatch["process"] = self.bound["process"]
        if status == "planned":
            attempt = update(attempt, {"status": "running", "native_dispatch": dispatch,
                                       "native_progress": {"phases": phases, "events": []}})
            self.store.commit("native-dispatch:" + case, [attempt])
        else:
            check(attempt["data"].get("native_dispatch") == dispatch, "Conflicting original dispatch")
        output = self.workspace(case) / "output"
        self.send("case", raw, case=case, driver=harness, timeout=self.worker.limits["timeout_seconds"])
        expected = {f"{phase['name']}.{i}.{stream}" for phase in recipe["phases"]
                    for i in range(len(phase["argv"])) for stream in ("stdout", "stderr")}
        expected.update({"trace.json", "result.json", "evidence.tar"})
        received = {}
        for _ in range(len(expected) + len(phases) * 2 + 1):
            header, data = self.receive(case)
            if header["kind"] == "returned":
                break
            if header["kind"] == "progress":
                check(len(data) <= 65536, "Oversized progress")
                if self.resuming:
                    # Earlier progress may have been journaled before the outage.
                    continue
                atomic_write(output / "progress.json", data)
                attempt = self.save_progress(attempt, case, output, digest)
                events = attempt["data"]["native_progress"]["events"]
                if events:
                    save(self.directory / "phase.json", {"case": case, "at": header["at"], **events[-1]})
                continue
            check(header["kind"] == "file" and header["name"] in expected, "Unexpected worker output")
            filename = header["name"]
            expected.remove(filename)
            check("/" not in filename and "\\" not in filename, "Invalid output name")
            if status in ("planned", "running"):
                atomic_write(output / filename, data, mode=0o600)
            else:
                check(read_regular(output / filename, max(self.capture_limit, BINARY_LIMIT)) == data,
                      "Retained case output changed during recovery")
            received[filename] = {"size": len(data), "sha256": header["digest"]}
        check(header["kind"] == "returned" and header["recipe"] == digest and header["host"] == self.bound["machine"]
              and 0 < header["started_ns"] <= header["ended_ns"], "Missing case completion")
        report, files, archive = observation(output, recipe, digest, None, capture_limit=self.capture_limit,
                                             cooperative_cancellation=self.cancelled())
        check(archive is not None or report["tag"] == "ArtifactLimit", "Unverified case evidence")
        if status in ("planned", "running"):
            self.install(attempt, report, files, archive, recipe, harness)
        else:
            check(attempt["data"]["native_result"] == report, "Retained case differs from worker response")
        self.transfers.append({"attempt": case, "recipe": digest, "files": received, "host": header["host"],
                               "started_ns": header["started_ns"], "ended_ns": header["ended_ns"]})
