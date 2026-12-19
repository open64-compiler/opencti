#!/usr/bin/env python3
"""Drop one response and block only the pinned test worker's exchange until it finishes."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

root = Path(sys.argv[0]).parent
config = json.loads((root / "proxy-config.json").read_text())
binary = config["binary"]
args = sys.argv[1:]
mode = config["mode"]
if mode == "direct":
    matched = (config["target"] in args and args[-2:] == [config["script"], "exchange"])
else:
    if ("job_file" in config and Path(config["job_file"]).is_file()
            and args[:2] == ["--host", "ssh://" + config["target"]] and len(args) > 4):
        jobs = json.loads(Path(config["job_file"]).read_text())
        job = jobs.get(config["run_key"], {})
        matching = [t.get("endpoint", {}).get("container") for t in job.get("tasks", {}).values()
                    if t.get("machine") == config["machine"]]
        if args[4] in matching:
            config["container"] = args[4]
    matched = (args[:5] == ["--host", "ssh://" + config["target"], "exec", "-i", config["container"]]
               and len(args) > 8 and "/tmp/dtm-channel" in args[-4] and args[-3] == "1")
if not matched:
    os.execv(binary, [binary, *args])

data = sys.stdin.buffer.read()
if mode == "direct":
    request = json.loads(data.splitlines()[0])
    if request["owner"] != config["owner"]:
        raise SystemExit("Refusing an unexpected direct worker exchange")

state_file = root / "fault.json"
if state_file.exists():
    state = json.loads(state_file.read_text())
    if "finished_before_reconnect" not in state:
        if mode == "direct":
            check = [binary, "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                     "-oConnectTimeout=5", config["target"], "/usr/bin/test", "-f",
                     "/tmp/opencti-dtm-" + config["owner"] + "/finished"]
        else:
            code = ("from pathlib import Path\nimport json\n"
                    "headers = [json.loads(p.open('rb').readline()) for p in Path('/tmp/dtm-channel').glob('1.*.out')]\n"
                    "raise SystemExit(0 if any(h['kind'] == 'finished' for h in headers) else 1)")
            check = [binary, "--host", "ssh://" + config["target"], "exec", config["container"],
                     "/usr/bin/python3", "-c", code]
        result = subprocess.run(check, capture_output=True, timeout=10)
        if result.returncode:
            state["denied_exchanges"] += 1
            state_file.write_text(json.dumps(state, indent=2) + "\n")
            raise SystemExit(255)
        state["finished_before_reconnect"] = time.time()
        state_file.write_text(json.dumps(state, indent=2) + "\n")
result = subprocess.run([binary, *args], input=data, capture_output=True, timeout=25)
if not state_file.exists() and result.returncode == 0 and result.stdout and data:
    response = json.loads(result.stdout.splitlines()[0])
    if response["kind"] == "accepted":
        state = {"mode": mode, "worker": config.get("container", config.get("owner")),
                 "dropped_acknowledgements": 1, "acknowledgement_kind": response["kind"],
                 "request_sha256": hashlib.sha256(data).hexdigest(), "dropped_at": time.time(),
                 "denied_exchanges": 0}
        state_file.write_text(json.dumps(state, indent=2) + "\n")
        raise SystemExit(255)
sys.stdout.buffer.write(result.stdout)
sys.stderr.buffer.write(result.stderr)
raise SystemExit(result.returncode)
