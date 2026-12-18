"""Live local OpenPy → reserved workstation NVCC → Nsight Systems acceptance."""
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
sys.path.insert(0, str(ROOT))
from cti.dtm_pools import save
from cti.serve import make_server
from cti.store import Store, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--compiler-pool", type=Path, required=True)
    parser.add_argument("--cpu-packet", type=Path, required=True)
    parser.add_argument("--unit", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--staging", required=True)
    parser.add_argument("--nsys", required=True)
    parser.add_argument("--browser", action="store_true", help="Wait for actual administrator UI submission")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    base = args.directory
    base.mkdir(mode=0o700)
    spool = base / "pool"
    spool.mkdir(mode=0o700)
    store = Store.create(base / "state")
    old = json.loads((args.compiler_pool / "config.json").read_text())
    open64_machine = next(name for name, spec in old["linux_hosts"].items() if spec.get("compiler"))
    open64 = old["linux_hosts"][open64_machine]["compiler"]
    gcc_machine = next(name for name, spec in old["linux_hosts"].items() if not spec.get("compiler"))
    tm = [sys.executable, "-B", str(ROOT / "bin/TM.py"), "--state-dir", str(store.root)]
    cpu_plan = json.loads(subprocess.check_output([*tm, "plan", "--archive", str(args.cpu_packet),
                                                   "--linux-toolchain", open64["toolchain"]]))["plan_id"]
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    physical = next(spec for spec in old["physical_hosts"].values() if open64_machine in spec["profiles"])
    physical["nsys"] = args.nsys
    old.update(approved_plans=[cpu_plan], approved_gpu_plans=[],
               gpu_hosts={open64_machine: {"staging": args.staging}},
               admin={"actor": "operator", "token": admin}, client={"actor": "tester", "token": client},
               gpu_frontends={"openpy": {"image": args.image, "revision": args.revision}},
               gpu_pipeline_sources={"ada-gemm": {
                   "unit": str(args.unit.resolve()), "test": "Ada GEMM from Python", "target": "sm_89",
                   "memory_mib": 1024, "device": "rtx_5000_ada", "timeout_seconds": 150,
                   "frontend_timeout_seconds": 180, "frontend_inputs": ["pilot_gemm.py"],
                   "generated_cuda": "selected.cu", "profile_entry": "gemm",
                   "artifacts": ["gemm-output.f32", "kernel.sass", "cubins.txt", "run.sha256"],
                   "evidence": ["selected.cu", "selected.B", "selected.T", "pilot_gemm.B", "pilot_gemm.T",
                                "openpy.log", "whirl2c.log", "openpy.phase.t", "decision-journal.txt",
                                "compiler.sha256", "before-after.diff"],
               }})
    save(spool / "config.json", old)
    (spool / "site.xml").write_bytes((args.compiler_pool / "site.xml").read_bytes())
    key = "ada-openpy-nvcc-nsys"
    with make_server(0, store.root, dtm_pool_root=spool) as server:
        port = server.server_address[1]
        Thread(target=server.serve_forever, daemon=True).start()
        (base / "url").write_text(f"http://127.0.0.1:{port}\n")
        print(f"Cross-compilation administrator http://127.0.0.1:{port}/dtm-pools", flush=True)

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
                                       reason="OpenPy cross-compilation qualification"))

        def jobs(data):
            return {j["run_key"]: j for j in data["jobs"]}

        def wait(predicate, timeout=240):
            until = time.monotonic() + timeout
            last = None
            while time.monotonic() < until:
                data = request()
                current = [(j["run_key"], j["state"], j.get("frontend", {}).get("state"), j.get("totals")) for j in data["jobs"]]
                if current != last:
                    print(json.dumps(current), flush=True)
                    last = current
                if predicate(data):
                    return data
                time.sleep(.5)
            raise AssertionError([(j["run_key"], j["state"], j.get("queue_reason"), j["tasks"]) for j in data["jobs"]])

        try:
            change("capacity-grants", machine=open64_machine, slots=2, expires=0)
            change("capacity-grants", machine=gcc_machine, slots=1, expires=0)
            change("machines/" + open64_machine + "/enable")
            change("machines/" + gcc_machine + "/enable")
            wait(lambda d: d["hardware"][0]["gpu"].get("nsys_version"))
            request("gpu-pipelines", {"source": "ada-gemm", "frontend": "openpy", "profiler": "nsys"},
                    client, 403)
            (base / "ready").touch()
            if args.browser:
                print("Waiting for the administrator page to register and submit the GPU plan", flush=True)
                data = wait(lambda d: key in jobs(d))
            else:
                plan = request("gpu-pipelines", {"source": "ada-gemm", "frontend": "openpy", "profiler": "nsys"})
                request("jobs", {"plan": plan["id"], "run_key": key}, client)
            request("jobs", {"plan": cpu_plan, "run_key": "open64-sync"}, client)
            data = wait(lambda d: jobs(d)[key].get("frontend", {}).get("state") == "completed"
                        or jobs(d)[key]["state"] in ("completed", "incomplete", "failed"))
            pipeline = jobs(data)[key]
            assert pipeline["frontend"]["state"] == "completed", pipeline
            assert pipeline["frontend"]["cuda_sha256"]
            print("Fresh CUDA and frontend journal retained", flush=True)
            data = wait(lambda d: all(jobs(d)[k]["state"] in ("completed", "incomplete", "cancelled", "failed")
                                      for k in (key, "open64-sync")), 600)
            pipeline, cpu = (jobs(data)[k] for k in (key, "open64-sync"))
            records = store.records()
            manifest = next(r["data"] for r in records if r["kind"] == "manifest"
                            and r["key"][:2] == ["dtm-workstation-gpu", key])
            files = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
            gpu = json.loads(store.read_object(files["gpu.json"]))
            observation = json.loads(store.read_object(files["result.json"]))
            end = json.loads(store.read_object(files["terminal.json"]))["finished"]
            transfer = json.loads((spool / cpu["ticket"] / "units/1/transfer.json").read_text())
            overlap = [min(case["ended_ns"]/1e9, end) - max(case["started_ns"]/1e9, gpu["lock_acquired"])
                       for case in transfer["cases"]]
            result = {"pipeline": pipeline, "cpu": cpu, "gpu": gpu, "observation": observation,
                      "evidence": files, "overlap_seconds": sum(t for t in overlap if t > 0),
                      "overlap_cases": sum(t > 0 for t in overlap), "claims": data["gpu_claims"],
                      "dashboard": f"http://127.0.0.1:{port}"}
            save(base / "acceptance.json", result)
            assert pipeline["totals"] == [1, 1, 0] and observation["profiling"]["returncode"] == 0, pipeline
            assert cpu["totals"] == [71, 71, 0], cpu
            assert files["frontend/compiler/selected.cu"] == pipeline["frontend"]["cuda_sha256"]
            assert store.read_object(files["profile.nsys-rep"]) and b"ai_matmul_tile_f32" in store.read_object(files["profile.csv"])
            assert not data["gpu_claims"] and result["overlap_cases"] > 0
            print("Confirmed OpenPy generation, NVCC execution, Nsight profiling and overlapping Open64 regressions", flush=True)
            if args.serve:
                while True:
                    time.sleep(30)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
