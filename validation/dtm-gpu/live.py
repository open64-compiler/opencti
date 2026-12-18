"""Opt-in acceptance on a provisioned native Linux SSH GPU worker."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "validation/dtm-python-worker")]
from managed import packet
from cti.dtm_gpu import pin
from cti.dtm_pools import save
from cti.serve import make_server
from cti.store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--probe", required=True, type=Path)
    parser.add_argument("--host", required=True)
    parser.add_argument("--script", required=True)
    parser.add_argument("--nvcc", required=True)
    parser.add_argument("--staging", required=True)
    parser.add_argument("--target", default="sm_89")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    base = args.directory
    base.mkdir(mode=0o700)
    probe = json.loads(args.probe.read_text())
    spool = base / "pool"
    spool.mkdir(mode=0o700)
    source = base / "cuda"
    source.mkdir()
    (source / "check.cu").write_text("""#include <cuda_runtime.h>
#include <cstdio>
__global__ void add(int *n) { *n = 42; }
int main() {
    int *d, n = 0;
    if (cudaMalloc(&d, sizeof(int)) != cudaSuccess) return 2;
    add<<<1,1>>>(d);
    if (cudaMemcpy(&n, d, sizeof(int), cudaMemcpyDeviceToHost) != cudaSuccess) return 3;
    cudaFree(d);
    std::printf("%d\\n", n);
    return n == 42 ? 0 : 1;
}
""")
    launcher = source / "run-cti-test.sh"
    launcher.write_text('''#!/bin/sh
set -eu
"$NVCC" -arch="$CTI_GPU_ARCH" check.cu -o check
./check > actual.out
printf '42\\n' > expected.out
diff -u expected.out actual.out > compare.results
sleep 12
''')
    launcher.chmod(0o700)
    gpu = pin(spool, source, "CUDA kernel check", args.target, 1024, 90, ["actual.out"])
    wrong = pin(spool, source, "Unmatched CUDA target", "sm_999", 1024, 90, [])
    store = Store.create(base / "state")
    config = base / "tm.json"
    save(config, {})
    archive = base / "cpu.tar"
    archive.write_bytes(packet(probe["platform"], physical=True, units=["Regression/First"]))
    tm = [sys.executable, "-B", str(ROOT / "bin/TM.py"), "--state-dir", str(store.root), "--config", str(config)]
    cpu = json.loads(subprocess.check_output([*tm, "plan", "--archive", str(archive), "--linux-toolchain", probe["toolchain"]]))["plan_id"]
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    machine = "gpu-workstation"
    save(spool / "config.json", {"backend": "linux", "platform": probe["platform"], "linux_toolchain": probe["toolchain"],
         "linux_hosts": {machine: {"ssh": args.host, "host_id": probe["host_id"], "script": args.script}},
         "physical_hosts": {machine: {"profiles": [machine], "nvcc": args.nvcc}},
         "gpu_hosts": {machine: {"staging": args.staging}}, "approved_gpu_plans": [gpu, wrong],
         "approved_plans": [cpu], "admin": {"actor": "operator", "token": admin},
         "client": {"actor": "tester", "token": client}})
    (spool / "site.xml").write_text(f'<dTM><machine><host>{machine}</host><os>Linux</os><arch>x86_64</arch><cpus>1</cpus><service>native</service></machine><pool><name>Default</name><host>{machine}</host></pool></dTM>')
    with make_server(args.port, store.root, dtm_pool_root=spool) as server:
        port = server.server_address[1]
        Thread(target=server.serve_forever, daemon=True).start()
        def request(route="pools", body=None, token=admin):
            conn = HTTPConnection("127.0.0.1", port, timeout=60)
            conn.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                         None if body is None else json.dumps(body),
                         {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = conn.getresponse()
            data = json.load(response)
            conn.close()
            assert response.status == 200, (route, response.status, data)
            return data["data"]
        def change(route, **fields):
            return request(route, dict(fields, revision=request()["revision"], operation=secrets.token_hex(16),
                                       reason="Combined CPU and GPU qualification"))
        def submit(key, plan):
            return request("jobs", {"run_key": key, "plan": plan}, client)
        def wait(predicate, seconds=160):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                data = request()
                if predicate(data):
                    return data
                time.sleep(.5)
            raise AssertionError([(j["run_key"], j["state"], j.get("queue_reason"), j["tasks"]) for j in data["jobs"]])
        def jobs(data):
            return {j["run_key"]: j for j in data["jobs"]}
        try:
            change("capacity-grants", machine=machine, slots=2, expires=0)
            change("machines/" + machine + "/enable")
            data = wait(lambda d: d["hardware"][0]["gpu"]["state"] == "detected")
            assert len(data["hardware"][0]["gpu"]["devices"]) >= 2
            submit("cpu", cpu)
            submit("gpu-one", gpu)
            mismatch = submit("wrong-target", wrong)
            assert mismatch["state"] == "queued"
            data = wait(lambda d: all(jobs(d)[k]["state"] == "running" for k in ("cpu", "gpu-one")))
            assert data["machines"][machine]["active"] == 2 and len(data["gpu_claims"]) == 1
            print("CPU and GPU both admitted under the two-slot grant", flush=True)
            submit("gpu-two", gpu)
            data = wait(lambda d: jobs(d)["gpu-two"].get("gpu") and jobs(d)["gpu-two"]["state"] == "queued")
            assert len(data["gpu_claims"]) == 2 and data["machines"][machine]["active"] <= 2
            assert not jobs(data)["wrong-target"].get("gpu")
            request("jobs/wrong-target/cancel", {}, client)
            data = wait(lambda d: all(jobs(d)[key]["state"] == "completed" for key in ("cpu", "gpu-one", "gpu-two")))
            first = jobs(data)["gpu-one"]
            second = jobs(data)["gpu-two"]
            assert first["gpu"]["uuid"] != second["gpu"]["uuid"]
            assert all(jobs(data)[k]["totals"] == [1, 1, 0] for k in ("cpu", "gpu-one", "gpu-two"))
            assert not data["gpu_claims"]
            cpu_job = jobs(data)["cpu"]
            transfer = json.loads((spool / cpu_job["ticket"] / "units/1/transfer.json").read_text())["cases"][0]
            gpu_manifest = next(r["data"] for r in store.records()
                                if r["kind"] == "manifest" and r["key"][:2] == ["dtm-workstation-gpu", "gpu-one"])
            evidence = {entry["path"]: entry["sha256"] for entry in gpu_manifest["entries"]}
            gpu_start = json.loads(store.read_object(evidence["gpu.json"]))["lock_acquired"]
            gpu_end = json.loads(store.read_object(evidence["terminal.json"]))["finished"]
            overlap = min(transfer["ended_ns"] / 1e9, gpu_end) - max(transfer["started_ns"] / 1e9, gpu_start)
            assert overlap > 0
            print("Both GPU workloads passed on different physical UUIDs; CPU test passed", flush=True)
            submit("cancel-gpu", gpu)
            data = wait(lambda d: jobs(d)["cancel-gpu"]["state"] == "running")
            request("jobs/cancel-gpu/cancel", {}, client)
            data = wait(lambda d: jobs(d)["cancel-gpu"]["state"] == "cancelled")
            assert not data["gpu_claims"]
            print("Running GPU cancellation released the reservation and shared slot", flush=True)
            save(base / "acceptance.json", {"port": port, "jobs": data["jobs"], "hardware": data["hardware"],
                                             "gpu_claims": data["gpu_claims"], "grant": data["grants"][machine],
                                             "cpu_gpu_overlap_seconds": overlap})
            print("Dashboard and pool API: http://127.0.0.1:" + str(port) + "/dtm-pools", flush=True)
            if args.serve:
                while True:
                    time.sleep(30)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
