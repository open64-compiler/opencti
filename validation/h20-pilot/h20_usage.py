"""Collect a read-only usage snapshot when run on the H20 submit/compute host."""
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys


def run(*args):
    result = subprocess.run(args, text=True, capture_output=True, timeout=12,
                            env={**os.environ, "TZ": "UTC", "LC_ALL": "C"})
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"{args[0]} exited {result.returncode}")
    return result.stdout


def queue(partition):
    return [line.split("|", 3) for line in
            run("squeue", "-h", f"--partition={partition}", "-o", "%i|%u|%T|%R").splitlines()]


def history(partition, start):
    since = start.strftime("%Y-%m-%dT%H:%M:%S")
    records = run("sacct", "-X", "-nP", f"--partition={partition}", "-S", since,
                  "-o", "JobIDRaw,User,State,Submit")
    users = Counter()
    states = Counter()
    seen = set()
    for job, user, state, submitted in csv.reader(records.splitlines(), delimiter="|"):
        if not submitted or submitted == "Unknown" or submitted < since or job in seen:
            continue
        seen.add(job)
        users[user or "Unknown"] += 1
        states[state.split()[0]] += 1
    return {"total": len(seen), "by_user": users.most_common(),
            "by_state": states.most_common()}


def activity():
    gpu_ids = dict(csv.reader(run("nvidia-smi", "--query-gpu=uuid,index",
                                  "--format=csv,noheader,nounits").splitlines(),
                              skipinitialspace=True))
    records = run("nvidia-smi", "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
                  "--format=csv,noheader,nounits")
    rows = []
    for gpu, pid, memory in csv.reader(records.splitlines(), skipinitialspace=True):
        if not pid.isdecimal():
            continue
        process = Path("/proc") / pid
        owner = "Unknown"
        association = "Unknown"
        try:
            status = (process / "status").read_text()
            match = re.search(r"^Uid:\s+\d+\s+(\d+)", status, re.MULTILINE)
            if match:
                uid = int(match[1])
                try:
                    owner = pwd.getpwuid(uid).pw_name
                except KeyError:
                    owner = str(uid)
            cgroup = (process / "cgroup").read_text()
            match = re.search(r"(?:^|/)job_([0-9]+)(?:/|\.scope|$)", cgroup, re.MULTILINE)
            if cgroup.strip():
                association = f"Slurm job {match[1]}" if match else "No Slurm job cgroup"
        except OSError:
            pass
        rows.append([gpu_ids.get(gpu, gpu), pid, owner, memory, association])
    return rows


def snapshot(partition):
    now = datetime.now(timezone.utc)
    result = {"collected_at": now.isoformat(timespec="seconds"), "partition": partition}
    for key, collect in (("queue", lambda: queue(partition)),
                         ("history", lambda: history(partition, now - timedelta(days=7))),
                         ("gpu", activity)):
        try:
            result[key] = {"data": collect()}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result[key] = {"error": str(exc)}
    return result


if __name__ == "__main__":
    print(json.dumps(snapshot(sys.argv[1])))
