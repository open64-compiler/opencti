"""Restart the qualified managed GPU pool while an attempt is running."""
import argparse
from http.client import HTTPConnection
import json
import os
import subprocess
from pathlib import Path
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cti.dtm_gpu import pin
from cti.dtm_pools import save
from cti.serve import make_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--ada-source", type=Path, help="Optional approved Ada GEMM application Src directory")
    parser.add_argument("--suffix", default="", help="Optional suffix for a repeated qualification")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    base = args.directory
    spool = base / "pool"
    config = json.loads((spool / "config.json").read_text())
    target = json.loads((spool / "gpu-plans" / config["approved_gpu_plans"][0] / "plan.json").read_text())["requirements"]["target"]
    fixture = pin(spool, base / "cuda", "CUDA kernel check", target, 1024, 90, ["actual.out"])
    if fixture not in config["approved_gpu_plans"]:
        config["approved_gpu_plans"].append(fixture)
    deadline_plan = pin(spool, base / "cuda", "CUDA deadline fixture", target, 1024, 2, [])
    if deadline_plan not in config["approved_gpu_plans"]:
        config["approved_gpu_plans"].append(deadline_plan)
    if args.ada_source:
        gemm = pin(spool, args.ada_source, "Ada GEMM", "sm_89", 1024, 120,
                   ["gemm-output.f32", "kernel.sass", "cubins.txt", "run.sha256"])
        if gemm not in config["approved_gpu_plans"]:
            config["approved_gpu_plans"].append(gemm)
    save(spool / "config.json", config)
    port = json.loads((base / "acceptance.json").read_text())["port"]
    token = config["client"]["token"]
    recover_key, deadline_key, gemm_key, cancel_key = (key + args.suffix for key in
                                                        ("recover-gpu", "deadline-gpu", "ada-gemm", "cancel-recovered"))

    def request(route, body=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=60)
        conn.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                     None if body is None else json.dumps(body),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        result = json.load(response)
        conn.close()
        assert response.status == 200, (route, response.status, result)
        return result["data"]

    def wait(key, predicate):
        for _ in range(240):
            job = request("jobs/" + key)
            if predicate(job):
                return job
            time.sleep(.5)
        raise AssertionError(job)

    with make_server(port, base / "state", dtm_pool_root=spool) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            request("jobs", {"plan": fixture, "run_key": recover_key})
            running = wait(recover_key, lambda j: j["state"] == "running")
            # Let the private worker receive its packet, then close the controller.
            time.sleep(4)
            print("Closing controller with a journaled GPU allocation", flush=True)
        finally:
            server.shutdown()

    with make_server(port, base / "state", dtm_pool_root=spool) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            recovered = wait(recover_key, lambda j: j["state"] == "completed")
            assert recovered["gpu"] == running["gpu"] and recovered["totals"] == [1, 1, 0]
            print("Recovered the original GPU attempt and its verified result", flush=True)
            receipt = {"recovered": recovered}
            request("jobs", {"plan": deadline_plan, "run_key": deadline_key})
            deadline = wait(deadline_key, lambda j: j["state"] == "incomplete")
            assert deadline["tasks"]["1"]["attempts"][0]["tag"] == "RemoteDeadline"
            receipt["deadline"] = deadline
            print("GPU deadline terminated the attempt and released its reservation", flush=True)
            request("jobs", {"plan": fixture, "run_key": cancel_key})
            wait(cancel_key, lambda j: j["state"] == "running")
            time.sleep(3)
            request("jobs/" + cancel_key + "/cancel", {})
            cancelled = wait(cancel_key, lambda j: j["state"] == "cancelled")
            assert cancelled["tasks"]["1"]["attempts"][0]["tag"] == "RemoteCancelled"
            receipt["cancelled"] = cancelled
            print("GPU cancellation confirmed after a worker started", flush=True)
            if args.ada_source:
                command = [sys.executable, "-B", str(ROOT / "bin/TM.py"), "--state-dir", str(base / "state"),
                           "run", "--provider", "java-dtm", "--dtm-port", str(port),
                           "--plan", gemm, "--run-key", gemm_key]
                result = json.loads(subprocess.check_output(command, env={**os.environ, "OPENCTI_DTM_TOKEN": token},
                                                            timeout=160))
                assert result["totals"] == [1, 1, 0], result
                receipt["ada_gemm"] = result
                print("Existing Ada GEMM passed through dTM", flush=True)
            save(base / "recovery.json", receipt)
            (base / "url").write_text(f"http://127.0.0.1:{port}\n")
            print(f"http://127.0.0.1:{port}/dtm-pools", flush=True)
            if args.serve:
                while True:
                    time.sleep(30)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
