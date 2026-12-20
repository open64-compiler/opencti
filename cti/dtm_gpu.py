"""Register pinned CUDA applications and reserve workstation GPUs for managed dTM."""
import argparse
import base64
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from . import dtm_frontend, remote_gpu
from .backends import h20_worker as worker
from .dtm_hosts import ARCH
from .dtm_pools import check, save
from .ingest import Batch
from .records import identity
from .snapshots import read_regular
from .store import atomic_write, canonical, sha256

CAMPAIGN = "dtm-workstation-gpu"


def requirements(label, target, memory_mib, timeout, model, platform):
    check(re.fullmatch(r"sm_[0-9]{2,3}", target) and type(memory_mib) is int and memory_mib > 0
          and type(timeout) is int and 1 <= timeout <= 1800 and platform in ARCH
          and label and len(label) <= 200, "Invalid GPU requirements")
    return {"device_type": "gpu", "gpu_count": 1, "cpu_slots": 1, "target": target,
            "memory_mib": memory_mib, "model": model, "platform": platform,
            "timeout_seconds": timeout}


def persist_plan(root, label, required, packet, **extra):
    launcher = remote_gpu.SOURCE.read_bytes()
    plan = {"schema": "opencti.dtm-gpu-plan/v1", "test": label, "requirements": required,
            "packet_sha256": sha256(packet), "launcher_sha256": sha256(launcher), **extra}
    identifier = sha256(canonical(plan))
    directory = root / "gpu-plans" / identifier
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(directory / "packet.json", packet, mode=0o600)
    atomic_write(directory / "worker.py", launcher, mode=0o600)
    save(directory / "plan.json", plan)
    return identifier


def pin(root, source, label, target, memory_mib, timeout, artifacts, model=None, platform="linux/amd64"):
    """Operator-only registration. The pinned application contains an executable compare driver."""
    required = requirements(label, target, memory_mib, timeout, model, platform)
    inputs = sorted(str(f.relative_to(source)) for f in source.rglob("*") if f.is_file())
    check(not set(artifacts) & {"terminal.json", "packet.json", "worker.py", "remote-manifest.json"},
          "Artifact conflicts with GPU reservation evidence")
    packet = remote_gpu.make_packet(source, inputs, "run-cti-test.sh", [], artifacts,
                                    "/usr/local/cuda/bin/nvcc")
    return persist_plan(root, label, required, packet)


def pin_pipeline(root, source, frontend, profiler):
    required = requirements(source["test"], source["target"], source["memory_mib"], source["timeout_seconds"],
                            source.get("model"), source.get("platform", "linux/amd64"))
    packet, specification = dtm_frontend.configured_plan(source, frontend, profiler)
    return persist_plan(root, source["test"], required, packet, frontend=specification)


def load(root, identifier):
    directory = root / "gpu-plans" / identifier
    raw = read_regular(directory / "plan.json")
    plan = json.loads(raw)
    packet = read_regular(directory / "packet.json", worker.LIMIT)
    launcher = read_regular(directory / "worker.py", worker.LIMIT)
    check(sha256(raw) == identifier and sha256(packet) == plan["packet_sha256"]
          and sha256(launcher) == plan["launcher_sha256"], "GPU plan input digest mismatch")
    return plan, packet, launcher


def matches(device, requirements):
    return (device["target"] == requirements["target"] and device["memory_mib"] >= requirements["memory_mib"]
            and (not requirements["model"] or device["model"] == requirements["model"]))


class GpuScheduler:
    def __init__(self, managed):
        self.m = managed
        self.root = managed.root
        self.hosts = managed.config.get("gpu_hosts", {})
        check(isinstance(self.hosts, dict), "Configure GPU worker staging paths")
        for machine, spec in self.hosts.items():
            target = managed.hardware.targets.get(machine, {})
            label = managed.hardware.members.get(machine)
            nvcc = managed.hardware.hosts.get(label, {}).get("nvcc")
            check(managed.direct and machine in managed.inventory.state["profiles"]
                  and target.get("ssh") and nvcc and isinstance(spec, dict) and set(spec) == {"staging"},
                  "GPU workers require a mapped, trusted direct Linux SSH profile and nvcc")
            remote_gpu.absolute(spec["staging"])
        self.plans = managed.config.get("approved_gpu_plans", [])
        check(isinstance(self.plans, list) and all(isinstance(p, str) and re.fullmatch(r"[0-9a-f]{64}", p)
                                                   for p in self.plans), "List approved GPU plan IDs")
        self.pipeline_sources = managed.config.get("gpu_pipeline_sources", {})
        self.frontends = managed.config.get("gpu_frontends", {})
        check(isinstance(self.pipeline_sources, dict) and isinstance(self.frontends, dict),
              "Configure approved local GPU pipeline sources and frontend images")
        self.registry = self.root / "registered-gpu-pipelines.json"
        registered = json.loads(self.registry.read_bytes()) if self.registry.exists() else []
        check(isinstance(registered, list) and all(isinstance(p, str) and worker.DIGEST.fullmatch(p)
                                                   for p in registered), "Invalid GPU pipeline registry")
        self.registered = registered
        self.plans = list(dict.fromkeys(self.plans + registered))
        self.metadata = {identifier: load(self.root, identifier)[0] for identifier in self.plans}
        self.frontend_pending = {}
        self.frontend_next = {}
        self.pending = {}
        self.next_poll = {}

    def catalog(self):
        return [{"id": identifier, **plan} for identifier, plan in self.metadata.items()]

    def pipeline_options(self):
        return {"sources": [{"id": key, "test": source["test"], "target": source["target"],
                             "memory_mib": source["memory_mib"]} for key, source in self.pipeline_sources.items()],
                "frontends": [{"id": key, "image": spec["image"], "revision": spec.get("revision")}
                              for key, spec in self.frontends.items()],
                "profilers": ["none"] + (["nsys"] if any(spec.get("nsys")
                                                         for spec in self.m.hardware.hosts.values()) else [])}

    def register_pipeline(self, body):
        check(set(body) == {"source", "frontend", "profiler"}
              and body["source"] in self.pipeline_sources and body["frontend"] in self.frontends
              and body["profiler"] in self.pipeline_options()["profilers"],
              "Choose an approved source, frontend and profiler")
        identifier = pin_pipeline(self.root, self.pipeline_sources[body["source"]],
                                  self.frontends[body["frontend"]], body["profiler"])
        if identifier not in self.plans:
            self.metadata[identifier] = load(self.root, identifier)[0]
            self.registered.append(identifier)
            save(self.registry, self.registered)
            self.plans.append(identifier)
        return {"id": identifier, **self.metadata[identifier]}

    def claims(self):
        return {job["gpu"]["uuid"]: {"run_key": job["run_key"], "machine": job["gpu"]["machine"],
                                    "pool": job["gpu"].get("pool"), "state": job["state"]}
                for job in self.m.jobs.values()
                if job.get("gpu") and job["state"] not in {"completed", "cancelled", "incomplete", "failed"}}

    def eligible(self, job):
        state = self.m.inventory.state
        arch = ARCH[job["requirements"]["platform"]]
        for pool in job["pool"].split("/"):
            for machine in state["pools"].get(pool, []):
                if machine in self.hosts and state["architectures"][machine] == arch:
                    if job.get("frontend", {}).get("profiler") == "nsys":
                        label = self.m.hardware.members[machine]
                        if not self.m.hardware.hosts[label].get("nsys"):
                            continue
                    yield pool, machine

    def submit(self, body, actor, priority):
        plan, _, _ = load(self.root, body["plan"])
        job = {**body, "owner": actor, "priority": priority, "arch": ARCH[plan["requirements"]["platform"]],
               "requirements": plan["requirements"], "gpu_job": True, "generation": self.m.generation,
               "ticket": uuid4().hex, "group": None, "state": "queued", "created": time.time(),
               "queue_reason": "Waiting for a compatible GPU and enabled CPU grant",
               "tasks": {"1": {"unit": plan["test"], "state": "queued"}}}
        if plan.get("frontend"):
            job["frontend"] = {"state": "queued", "image": plan["frontend"]["image"],
                               "revision": plan["frontend"].get("revision"), "profiler": plan["frontend"]["profiler"]}
            job["queue_reason"] = "Waiting for local CUDA generation"
        check(any(self.eligible(job)), "No configured GPU worker in the requested pools", 409)
        self.m.jobs[body["run_key"]] = job
        save(self.m.journal, self.m.jobs)
        return job

    def prepare_frontend(self, job):
        if not job.get("frontend") or (job["frontend"]["state"] == "completed" and not job.get("cancel_requested")):
            return True
        ticket = job["ticket"]
        directory = self.root / ticket
        if ticket not in self.frontend_pending:
            if self.frontend_pending or self.frontend_next.get(ticket, 0) > time.monotonic():
                return False
            plan, raw, _ = load(self.root, job["plan"])
            directory.mkdir(mode=0o700, exist_ok=True)
            if job.get("cancel_requested"):
                (directory / "frontend.cancel").touch()
            job["frontend"]["state"] = "running"
            job["queue_reason"] = "Generating CUDA with the pinned local OpenPy image"
            save(self.m.journal, self.m.jobs)
            self.frontend_pending[ticket] = self.m.pool.submit(dtm_frontend.build, directory, plan, raw)
            return False
        future = self.frontend_pending[ticket]
        if not future.done():
            return False
        del self.frontend_pending[ticket]
        self.frontend_next[ticket] = time.monotonic() + 2
        task = job["tasks"]["1"]
        try:
            receipt = future.result()
            if receipt is None:
                return False
            job["frontend"].update(receipt)
            task.pop("error", None)
            if receipt["state"] == "completed" and not job.get("cancel_requested"):
                job["queue_reason"] = "Waiting for a compatible GPU and enabled CPU grant"
                save(self.m.journal, self.m.jobs)
                return True
            files = self.frontend_files(job)
            code = receipt["returncode"]
            verdict = "cancelled" if job.get("cancel_requested") or code == 130 else "timed_out" if code == 124 else "failed"
            tag = {"cancelled": "FrontendCancelled", "timed_out": "FrontendDeadline", "failed": "FrontendCompileErr"}[verdict]
            task["gpu_result"] = record(self.m.store, job, (verdict, tag, files, {"returncode": code}))
            job.pop("queue_reason", None)
            self.finish(job)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
            task["error"] = f"Frontend evidence pending ({type(error).__name__})"
            save(self.m.journal, self.m.jobs)
        return False

    def frontend_files(self, job):
        directory = self.root / job["ticket"]
        plan, raw, _ = load(self.root, job["plan"])
        receipt = json.loads(read_regular(directory / "frontend-receipt.json"))
        check(receipt["frontend_input_sha256"] == sha256(raw) and receipt["image"] == plan["frontend"]["image"]
              and receipt["target"] == plan["requirements"]["target"], "Frontend receipt identity mismatch")
        files = dtm_frontend.retained(directory, receipt)
        files["frontend/inputs.json"] = raw
        files["frontend/plan.json"] = canonical(plan)
        return files

    def admit(self, job):
        """Find a compatible free UUID, then queue its CPU slot with Java on that same host."""
        if not self.prepare_frontend(job):
            return
        inventory = self.m.inventory
        claimed = self.claims()
        for pool, machine in self.eligible(job):
            if machine in self.m.reservations.blocked or machine in inventory.unavailable:
                continue
            state = inventory.state
            reading = self.m.fleet.hosts.samples.get(machine, {})
            if (state["machines"].get(machine) != "enabled" or not state["grants"].get(machine)
                    or reading.get("at", 0) + 30 <= time.time()
                    or (0 < state["grants"][machine].get("expires", 0) <= time.time())):
                continue
            target = self.m.hardware.targets[machine]
            spec = self.m.hardware.hosts[self.m.hardware.members[machine]]
            sample = self.m.hardware.gpu(target["ssh"], spec["nvcc"], nsys=spec.get("nsys"))
            if job.get("frontend", {}).get("profiler") == "nsys" and not sample.get("nsys_version"):
                continue
            if sample["state"] != "detected" or not sample["toolkit"] or sample["at"] + 30 <= time.time():
                continue
            for device in sample["devices"]:
                if device["uuid"] in claimed or not matches(device, job["requirements"]):
                    continue
                self.bind(job, pool, machine, target, spec, device)
                return
        job["queue_reason"] = "Waiting for a compatible GPU and enabled CPU grant"

    def bind(self, job, pool, machine, target, spec, device):
        plan, raw, launcher = load(self.root, job["plan"])
        if job.get("frontend"):
            directory = self.root / job["ticket"]
            self.frontend_files(job)
            raw = read_regular(directory / "prepared-packet.json", worker.LIMIT)
            check(sha256(raw) == job["frontend"]["packet_sha256"], "Generated CUDA packet identity mismatch")
        packet = json.loads(raw)
        if plan.get("frontend", {}).get("profiler") == "nsys":
            packet["settings"]["profiler"] = {"kind": "nsys", "path": spec["nsys"],
                                              "entry": plan["frontend"]["profile_entry"]}
        board = {"uuid": device["uuid"], "model": device["model"], "target": "cuda/" + device["target"]}
        worker.check_workstation(board)
        packet["settings"].update(workstation=board, target=board["target"], gpu_count=1,
                                  nvcc=spec["nvcc"], host_id=target["host_id"], memory_mib=job["requirements"]["memory_mib"],
                                  timeout_seconds=job["requirements"]["timeout_seconds"])
        raw = canonical(packet)
        check(len(raw) <= worker.LIMIT, "Bound GPU packet exceeds size limit")
        directory = self.root / job["ticket"]
        directory.mkdir(mode=0o700, exist_ok=True)
        job["gpu"] = {**board, "machine": machine, "pool": pool, "host": target["ssh"], "host_id": target["host_id"],
                      "staging": self.hosts[machine]["staging"], "reservation_id": str(uuid4()),
                      "packet_sha256": sha256(raw), "launcher_sha256": sha256(launcher)}
        atomic_write(directory / "packet.json", raw, mode=0o600)
        atomic_write(directory / "worker.py", launcher, mode=0o600)
        save(self.m.journal, self.m.jobs)
        reply = self.m.command("OPENGRP", job["owner"], job["priority"], pool + ":" + machine, "Linux",
                               job["arch"], "null", 0, "scheduler.log", "native", "None",
                               job["ticket"], job["ticket"], 1)
        group = reply.split("%")[1]
        task = job["tasks"]["1"]
        ident = f"{group}:1:gpu"
        check(self.m.command("RUN", job["ticket"], 1, "gpu") == "ACCEPT%" + ident, "Invalid GPU task")
        job["group"] = group
        task.update(identity=ident, state="queued", machine=machine, gpu_uuid=board["uuid"])
        job["queue_reason"] = "Waiting for shared CPU admission"
        save(self.m.journal, self.m.jobs)
        check(self.m.command("CLSGRP", job["ticket"]) == "GRPQUEUED%" + group, "Uncertain GPU group close")

    def advance(self, job):
        """Keep transport outside the controller lock. A lost SSH connection retains both claims."""
        ticket = job["ticket"]
        if ticket not in self.pending:
            if self.next_poll.get(ticket, 0) <= time.monotonic():
                self.pending[ticket] = self.m.pool.submit(step, self.root / ticket, job["gpu"].copy(),
                                                            bool(job.get("cancel_requested")))
            return
        future = self.pending[ticket]
        if not future.done():
            return
        del self.pending[ticket]
        self.next_poll[ticket] = time.monotonic() + 2
        task = job["tasks"]["1"]
        try:
            result = future.result()
            if result is None:
                task.pop("error", None)
                return
            if job.get("frontend"):
                result[2].update(self.frontend_files(job))
            receipt = record(self.m.store, job, result)
        except (OSError, ValueError, KeyError, TypeError, remote_gpu.TransportError) as exc:
            task["error"] = f"GPU evidence pending ({type(exc).__name__})"
            save(self.m.journal, self.m.jobs)
            return
        task.pop("error", None)
        task.update(gpu_result=receipt, finished=time.time())
        save(self.m.journal, self.m.jobs)
        if job["generation"] == self.m.generation:
            self.m.command("COMPLETE", ticket, task["identity"], 0)
        else:
            self.finish(job)
            self.m.probe()

    def finish(self, job):
        self.next_poll.pop(job["ticket"], None)
        self.frontend_next.pop(job["ticket"], None)
        task = job["tasks"]["1"]
        result = task["gpu_result"]
        verdict = result["status"]
        task.update(state="completed" if verdict in {"passed", "failed"} else verdict,
                    attempts=[result], run_id=result["run_id"])
        job["state"] = "completed" if verdict in {"passed", "failed"} else "cancelled" if verdict == "cancelled" else "incomplete"
        job["totals"] = [1, int(verdict == "passed"), int(verdict == "failed")] if job["state"] == "completed" else None
        save(self.m.journal, self.m.jobs)


def step(directory, route, cancelled):
    """Retry the same durable attempt, and collect only a terminal manifest."""
    packet = read_regular(directory / "packet.json", worker.LIMIT)
    launcher = read_regular(directory / "worker.py", worker.LIMIT)
    if sha256(packet) != route["packet_sha256"] or sha256(launcher) != route["launcher_sha256"]:
        raise ValueError("Wrong retained GPU inputs")
    backend = remote_gpu.SshBackend(route["host"])
    expected = route["packet_sha256"]
    # Repeating stage and start is safe after an interrupted SSH request.
    backend.transfer(route, "stage", expected, base64.b64encode(launcher).decode(), data=packet)
    if cancelled:
        backend.transfer(route, "cancel-workstation", expected)
    backend.transfer(route, "start-workstation", expected)
    marker = json.loads(backend.transfer(route, "manifest", '["terminal.json"]'))["files"]
    if not marker["terminal.json"]:
        return None
    settings = json.loads(packet)["settings"]
    names = ["terminal.json", "gpu.json", "result.json", "stdout.log", "stderr.log",
             "payload/compare.results", *["payload/" + name for name in settings["artifacts"]]]
    manifest = json.loads(backend.transfer(route, "manifest", json.dumps(names)))["files"]
    available = [info for info in manifest.values() if info is not None]
    if (set(manifest) != set(names) or
            any(not isinstance(s, dict) or set(s) != {"size", "sha256"}
                or type(s["size"]) is not int or not 0 <= s["size"] <= worker.ARTIFACT_LIMIT
                or not isinstance(s["sha256"], str) or not worker.DIGEST.fullmatch(s["sha256"])
                for s in available)
            or sum(s["size"] for s in available) > worker.COLLECTION_LIMIT):
        raise ValueError("Unexpected GPU collection")
    cache = directory / "objects"
    cache.mkdir(mode=0o700, exist_ok=True)
    files = {name.removeprefix("payload/"): remote_gpu.fetch_artifact(backend, route, cache, name, info)
             for name, info in manifest.items() if info is not None}
    terminal = json.loads(files["terminal.json"])
    observation = json.loads(files.get("result.json", b"{}"))
    gpu = json.loads(files.get("gpu.json", b"{}"))
    if (terminal["inputs_sha256"] != expected or
            any(item and item["inputs_sha256"] != expected for item in (observation, gpu)) or
            (gpu and (gpu["gpu"]["uuid"] != route["uuid"] or gpu["target"] != route["target"]
                      or gpu["gpu"]["name"] != route["model"] or gpu["host_id"] != route["host_id"]))):
        raise ValueError("GPU evidence identity mismatch")
    code = terminal["returncode"]
    if code == 130:
        verdict, tag = "cancelled", "RemoteCancelled"
    elif code in (124, 137):
        verdict, tag = "timed_out", "RemoteDeadline"
    elif (code == 0 and observation.get("verdict") == "passed" and gpu
          and all(manifest.values()) and files["compare.results"] == b""):
        verdict, tag = "passed", "SuccessExec"
    elif (code == 1 and observation.get("verdict") == "failed" and gpu
          and (observation.get("tag") != "DiffPgmOut" or files.get("compare.results"))):
        verdict, tag = "failed", observation["tag"]
    else:
        verdict, tag = "incomplete", "RemoteWorkerFailed"
    files.update({"remote-manifest.json": canonical(manifest), "packet.json": packet,
                  "worker.py": launcher, "reservation.json": canonical(route)})
    return verdict, tag, files, terminal


def record(store, job, result):
    verdict, tag, files, terminal = result
    test = job["tasks"]["1"]["unit"]
    gpu = job.get("gpu", {})
    frontend = job.get("frontend")
    run = [CAMPAIGN, job["run_key"]]
    attempt = [*run, test, "original"]
    batch = Batch()
    batch.add("campaign", [CAMPAIGN], {"label": "dTM Workstation GPU", "group": "remote-gpu"})
    batch.add("test", [CAMPAIGN, test], {"label": test})
    batch.add("run", run, {"label": job["run_key"], "state": "completed" if verdict in {"passed", "failed"} else "incomplete",
                           "totals": [1, int(verdict == "passed"), int(verdict == "failed")] if verdict in {"passed", "failed"} else None,
                           "target_machine": gpu.get("machine", "controller"), "hardware_requirements": job["requirements"],
                           "plan_id": job["plan"], "gpu_uuid": gpu.get("uuid"), "frontend": frontend})
    batch.add("attempt", attempt, {"label": test, "status": verdict, "category": verdict, "raw_tag": tag,
                                  "target": gpu.get("target", "cuda/" + job["requirements"]["target"]),
                                  "preservation": "verified remote evidence" if gpu else "verified frontend evidence",
                                  "launcher_returncode": terminal["returncode"], "harness": "registered-script"})
    if frontend:
        batch.add("phase", [*attempt, "OpenPy frontend"], {"phase": "OpenPy frontend", "order": 1,
                                                         "outcome": "passed" if frontend["state"] == "completed" else verdict,
                                                         "recipe": frontend["image"], "failure_returncode": frontend["returncode"]})
    if gpu:
        observation = json.loads(files.get("result.json", b"{}"))
        profile = observation.get("profiling")
        batch.add("phase", [*attempt, "GPU compile and compare"], {"phase": "GPU compile and compare",
                      "order": 2 if frontend else 1, "outcome": "passed" if profile else verdict,
                      "recipe": "NVCC application on reserved CUDA device"})
        if profile:
            batch.add("phase", [*attempt, "GPU profiling"], {"phase": "GPU profiling", "order": 3,
                      "outcome": "failed" if profile["returncode"] else "passed", "recipe": "Nsight Systems"})
    batch.artifact(attempt, files)
    batch.add("collection", attempt, {"state": "acknowledged", "manifest_version": 1})
    store.commit("dtm-gpu-collect:" + job["ticket"], batch.records, batch.objects)
    return {"test": test, "status": verdict, "tag": tag, "id": identity("attempt", attempt),
            "run_id": identity("run", run)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool-root", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--test", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--memory-mib", required=True, type=int)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--model")
    parser.add_argument("--platform", default="linux/amd64", choices=ARCH)
    parser.add_argument("--artifact", action="append", default=[])
    args = parser.parse_args()
    print(pin(args.pool_root, args.source, args.test, args.target, args.memory_mib, args.timeout,
              args.artifact, args.model, args.platform))


if __name__ == "__main__":
    main()
