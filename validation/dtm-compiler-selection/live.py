"""Qualify Open64, GCC, and NVCC execution profiles on one SSH Linux workstation."""
import argparse
from collections import Counter
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cti.dtm_gpu import pin
from cti.dtm_pools import save
from cti.serve import make_server
from cti.snapshots import Entry, archive_entries, pack
from cti.store import Store, sha256
from cti_regression import native_lno_schedule, native_local_schedule, native_sync_fetch_schedule, native_sync_schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--gcc-probe", type=Path, required=True)
    parser.add_argument("--open64-probe", type=Path, required=True)
    parser.add_argument("--installation", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--script", required=True)
    parser.add_argument("--nvcc", required=True)
    parser.add_argument("--staging", required=True)
    parser.add_argument("--ada-source", type=Path, required=True)
    parser.add_argument("--packet-dir", type=Path, help="Previously captured stock regression packets")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    base = args.directory
    base.mkdir(mode=0o700)
    gcc = json.loads(args.gcc_probe.read_text())
    open64 = json.loads(args.open64_probe.read_text())
    assert gcc["host_id"] == open64["host_id"] and gcc["platform"] == open64["platform"] == "linux/amd64"
    assert gcc["toolchain"] != open64["toolchain"]
    platform = gcc["platform"]
    spool = base / "pool"
    spool.mkdir(mode=0o700)
    store = Store.create(base / "state")
    tm = [sys.executable, "-B", str(ROOT / "bin/TM.py"), "--state-dir", str(store.root)]
    suites = {
        native_local_schedule.SYNC.name: native_local_schedule.SYNC.git_packet,
        native_sync_schedule.NAME: native_sync_schedule.git_packet,
        native_sync_fetch_schedule.NAME: native_sync_fetch_schedule.git_packet,
        native_local_schedule.FRONTEND.name: native_local_schedule.FRONTEND.git_packet,
        native_local_schedule.WOPT.name: native_local_schedule.WOPT.git_packet,
        native_lno_schedule.NAME: native_lno_schedule.git_packet,
        native_local_schedule.LNO.name: native_local_schedule.LNO.git_packet,
    }

    def packet(name):
        if args.packet_dir is not None:
            return (args.packet_dir / (name + ".tar")).read_bytes()
        return suites[name](ROOT)

    def plan(key, raw, compiler, fingerprint):
        entries = archive_entries(raw)
        registration = json.loads(entries["regression-suite.json"].data)
        registration["worker"].update(platform=platform, compiler=compiler)
        entries["regression-suite.json"] = Entry(0o644, json.dumps(registration).encode())
        options = entries["run.opt"].data.replace(b"export CC=/usr/bin/gcc", ("export CC=" + compiler).encode())
        entries["run.opt"] = Entry(0o644, options)
        archive = base / (key + ".tar")
        archive.write_bytes(pack(entries))
        data = json.loads(subprocess.check_output([*tm, "plan", "--archive", str(archive),
                                                   "--linux-toolchain", fingerprint]))
        return {**data, "packet_sha256": sha256(archive.read_bytes()), "compiler": compiler}

    cpu = {}
    for name in suites:
        key = "open64-" + name.removesuffix("-gcc")
        cpu[key] = plan(key, packet(name), open64["compiler"], open64["toolchain"])
    assert sum(len(p["tests"]) for p in cpu.values()) == 87
    gcc_key = "gcc-lno-control"
    gcc_plan = plan(gcc_key, packet(native_lno_schedule.NAME), "/usr/bin/gcc", gcc["toolchain"])
    bad = plan("wrong-fingerprint", packet(native_lno_schedule.NAME), open64["compiler"], gcc["toolchain"])
    gpu_id = pin(spool, args.ada_source, "Ada GEMM (NVCC)", "sm_89", 1024, 120,
                 ["gemm-output.f32", "kernel.sass", "cubins.txt", "run.sha256"])
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    profiles = ("workstation-open64", "workstation-gcc")
    common = {"ssh": args.host, "host_id": gcc["host_id"], "script": args.script}
    save(spool / "config.json", {
        "backend": "linux", "platform": platform, "linux_toolchain": gcc["toolchain"],
        "linux_hosts": {profiles[0]: {**common, "compiler": {"path": open64["compiler"], "root": args.installation,
                                                            "toolchain": open64["toolchain"]}},
                        profiles[1]: common},
        "physical_hosts": {"gpu-workstation": {"profiles": list(profiles), "nvcc": args.nvcc}},
        "gpu_hosts": {profiles[0]: {"staging": args.staging}},
        "approved_gpu_plans": [gpu_id],
        "approved_plans": [p["plan_id"] for p in [*cpu.values(), gcc_plan, bad]],
        "admin": {"actor": "operator", "token": admin}, "client": {"actor": "tester", "token": client},
    })
    machines = "".join(f"<machine><host>{h}</host><os>Linux</os><arch>x86_64</arch>"
                       f"<cpus>1</cpus><service>native</service></machine>" for h in profiles)
    (spool / "site.xml").write_text(f"<dTM>{machines}<pool><name>Default</name>"
                                   f"<host>{profiles[0]}</host><host>{profiles[1]}</host></pool>"
                                   f"<pool><name>GCC</name><host>{profiles[1]}</host></pool></dTM>")
    save(base / "plans.json", {**cpu, gcc_key: gcc_plan, "gpu": gpu_id, "wrong-fingerprint": bad})
    print("Prepared 87 Open64 regression cases, two GCC controls, and Ada GEMM", flush=True)

    with make_server(0, store.root, dtm_pool_root=spool) as server:
        port = server.server_address[1]
        Thread(target=server.serve_forever, daemon=True).start()
        (base / "url").write_text(f"http://127.0.0.1:{port}\n")
        print(f"http://127.0.0.1:{port}/dtm-pools", flush=True)

        def request(route="pools", body=None, token=admin, status=200):
            conn = HTTPConnection("127.0.0.1", port, timeout=60)
            try:
                conn.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                             None if body is None else json.dumps(body),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                response = conn.getresponse()
                data = json.load(response)
                assert response.status == status, (route, response.status, data)
                return data.get("data", data)
            finally:
                conn.close()

        def change(route, **fields):
            return request(route, dict(fields, revision=request()["revision"], operation=secrets.token_hex(16),
                                       reason="Open64, GCC and NVCC placement qualification"))

        def jobs(data):
            return {j["run_key"]: j for j in data["jobs"]}

        def wait(predicate, timeout=120):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                data = request()
                if predicate(data):
                    return data
                time.sleep(.5)
            raise AssertionError([ (j["run_key"], j["state"], j.get("queue_reason")) for j in data["jobs"] ])

        def submit(key, identifier, pool="Default"):
            return request("jobs", {"plan": identifier, "run_key": key, "pool": pool}, client)

        try:
            data = request()
            assert data["machines"][profiles[0]]["compiler"] == open64["compiler"]
            assert data["machines"][profiles[1]]["compiler"] == "/usr/bin/gcc"
            assert data["worker_limits"][profiles[0]] == data["worker_limits"][profiles[1]] == 35
            change("capacity-grants", machine=profiles[0], slots=2, expires=0)
            change("capacity-grants", machine=profiles[1], slots=1, expires=0)
            change("machines/" + profiles[0] + "/enable")
            change("machines/" + profiles[1] + "/enable")
            data = wait(lambda d: d["hardware"][0]["gpu"]["state"] == "detected")
            assert data["worker_limits"][profiles[0]] == 34 and data["worker_limits"][profiles[1]] == 33
            request("jobs", {"plan": bad["plan_id"], "run_key": "bad-fingerprint"}, client, 409)
            request("jobs", {"plan": next(iter(cpu.values()))["plan_id"], "run_key": "wrong-pool", "pool": "GCC"}, client, 409)
            print("Compiler fingerprint and incompatible pool rejected before dispatch", flush=True)
            first = next(iter(cpu))
            submit(first, cpu[first]["plan_id"])
            wait(lambda d: jobs(d)[first]["state"] == "running")
            gpu_key = "ada-gemm-nvcc"
            submit(gpu_key, gpu_id)
            data = wait(lambda d: jobs(d)[first]["state"] == "running" and jobs(d)[gpu_key]["state"] == "running")
            assert data["machines"][profiles[0]]["active"] == 2
            save(base / "concurrent.json", {"jobs": data["jobs"], "claims": data["gpu_claims"]})
            submit(gcc_key, gcc_plan["plan_id"], "GCC")
            for key, p in cpu.items():
                if key != first:
                    submit(key, p["plan_id"])
            terminal = {"completed", "incomplete", "failed", "cancelled", "unknown"}
            until = time.monotonic() + 900
            last = None
            while time.monotonic() < until:
                data = request()
                current = jobs(data)
                state = [(k, j["state"], j.get("totals")) for k, j in current.items()]
                if state != last:
                    print(json.dumps(state), flush=True)
                    last = state
                assert sum(v["active"] for v in data["machines"].values()) <= 3
                if len(current) == len(cpu) + 2 and all(j["state"] in terminal for j in current.values()):
                    break
                time.sleep(3)
            else:
                raise RuntimeError("Compiler selection qualification deadline")
            attempts = [a for k in cpu for task in current[k]["tasks"].values() for a in task.get("attempts", [])]
            open64_tasks = [t for k in cpu for t in current[k]["tasks"].values()]
            assert all(t["machine"] == profiles[0] and t["endpoint"]["compiler"] == open64["compiler"] for t in open64_tasks)
            assert all(t["machine"] == profiles[1] and t["endpoint"]["compiler"] == "/usr/bin/gcc"
                       for t in current[gcc_key]["tasks"].values())
            assert current[gcc_key]["totals"] == [2, 2, 0]
            assert current[gpu_key]["totals"] == [1, 1, 0] and not data["gpu_claims"]
            records = store.records()
            manifest = next(r["data"] for r in records if r["kind"] == "manifest"
                            and r["key"][:2] == ["dtm-workstation-gpu", gpu_key])
            evidence = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
            stdout = store.read_object(evidence["stdout.log"]).decode()
            assert "PASS: 16384 FP32 results match the CPU reference." in stdout
            gpu = json.loads(store.read_object(evidence["gpu.json"]))
            end = json.loads(store.read_object(evidence["terminal.json"]))["finished"]
            overlap = []
            for key in cpu:
                job = current[key]
                for tid, task in job["tasks"].items():
                    directory = spool / job["ticket"] / "units" / tid
                    transfer = json.loads((directory / "transfer.json").read_text())
                    for case, attempt in zip(transfer["cases"], task["attempts"]):
                        interval = max(0, min(case["ended_ns"] / 1e9, end)
                                       - max(case["started_ns"] / 1e9, gpu["lock_acquired"]))
                        if interval:
                            overlap.append({"test": attempt["test"], "seconds": interval})
            summary = {"selected": 87, "collected": len(attempts), "open64": dict(Counter(a["status"] for a in attempts)),
                       "open64_tags": dict(Counter(a["tag"] for a in attempts)),
                       "failures": [a for a in attempts if a["status"] != "passed"], "gcc": current[gcc_key]["totals"],
                       "gemm": current[gpu_key]["totals"], "overlap": overlap, "jobs": current,
                       "physical_hardware": data["hardware"], "claims": data["gpu_claims"], "dashboard": f"http://127.0.0.1:{port}"}
            save(base / "acceptance.json", summary)
            assert len(attempts) == 87 and overlap, summary
            print(f"Open64: {summary['open64']}; GCC controls passed; Ada GEMM passed; {len(overlap)} overlapping cases", flush=True)
            if args.serve:
                while True:
                    time.sleep(30)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
