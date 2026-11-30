"""Submit-side Slurm adapter for exclusive single-node GPU jobs."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

JOB = re.compile(r"([1-9][0-9]*)(?:;([A-Za-z0-9][A-Za-z0-9_.-]{0,63}))?")
TERMINAL = {
    "COMPLETED": "completed", "CANCELLED": "cancelled", "TIMEOUT": "timed_out",
    "FAILED": "failed", "OUT_OF_MEMORY": "failed", "NODE_FAIL": "failed",
    "BOOT_FAIL": "failed", "DEADLINE": "failed", "PREEMPTED": "failed",
    "REVOKED": "failed", "SPECIAL_EXIT": "failed",
}
QUEUED = {"PENDING", "REQUEUED", "REQUEUE_FED", "REQUEUE_HOLD"}
RUNNING = {"RUNNING", "SUSPENDED", "STOPPED", "SIGNALING", "RESIZING"}
FINISHING = {"COMPLETING", "STAGE_OUT"}

# This Python code runs inside the allocation, under the Slurm job owner.
LAUNCH = """\
import json
import os
from pathlib import Path
import sys

root, work_dir, argv = json.loads(sys.argv[1])
root = Path(root).resolve(strict=True)
work = Path(work_dir).resolve(strict=True)
executable = Path(argv[0]).resolve(strict=True)
if root not in work.parents or root not in executable.parents:
    sys.exit("staged workspace or executable escaped the reservation staging root")
if not work.is_dir() or not executable.is_file():
    sys.exit("staged workspace or executable is unavailable")
os.chdir(work)
os.execv(executable, argv)
"""


def state_code(state):
    return state.split()[0].rstrip("+") if state else ""


class SlurmUnavailable(RuntimeError):
    """A scheduler operation could not be confirmed."""


class LaunchRejected(RuntimeError):
    """No scheduler command was started."""


class Slurm:
    def __init__(self, profile, user):
        self.profile = profile
        self.user = user
        self.cluster = profile["cluster"]

    def run(self, utility, *args, script=None):
        env = {
            name: value for name, value in os.environ.items()
            if not name.startswith(("SBATCH_", "SQUEUE_", "SACCT_", "SCANCEL_"))
        }
        env["LC_ALL"] = "C"
        # Parse and request the journal's timestamps as UTC regardless of server timezone.
        env["TZ"] = "UTC"
        try:
            result = subprocess.run(
                [utility, f"--clusters={self.cluster}", *args],
                input=script, stdin=subprocess.DEVNULL if script is None else None,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15, env=env,
            )
        except FileNotFoundError as exc:
            if utility == "sbatch":
                raise LaunchRejected("sbatch is unavailable on the submit host") from exc
            raise SlurmUnavailable(f"{utility} is unavailable") from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SlurmUnavailable(f"{utility} did not complete") from exc
        if result.returncode:
            # An error after Slurm received the request cannot prove that no job exists.
            print(f"{utility} returned {result.returncode}: {result.stderr.strip()[:500]}", file=sys.stderr)
            raise SlurmUnavailable(f"{utility} returned a failure")
        return result.stdout.strip()

    def submit(self, token, job):
        profile = self.profile
        work = Path(job["work_dir"])
        args = [
            "--parsable", "--no-requeue", "--nodes=1", "--exclusive", "--gres=gpu:8", "--mem=0",
            f"--partition={profile['partition']}", f"--time={job['time_minutes']}",
            f"--job-name={token}", f"--chdir={work}",
            "--output=slurm-%j.out", "--error=slurm-%j.err",
        ]
        if "account" in profile:
            args.append(f"--account={profile['account']}")
        if "node" in profile:
            args.append(f"--nodelist={profile['node']}")
        payload = json.dumps([profile["staging_root"], job["work_dir"], job["argv"]], ensure_ascii=True)
        command = shlex.join(["python3", "-c", LAUNCH, payload])
        result = self.run("sbatch", *args, script=f"#!/bin/sh\nexec {command}\n")
        match = JOB.fullmatch(result)
        if not match or (match[2] and match[2] != self.cluster):
            raise SlurmUnavailable("sbatch returned an unexpected job identity")
        return match[1]

    def observe(self, token, job_id, since):
        live = {}
        output = self.run(
            "squeue", "--noheader", "--states=all", f"--user={self.user}",
            f"--job-name={token}", "--format=%i|%u|%j|%T|%r",
        )
        for line in output.splitlines():
            fields = line.split("|", 4)
            if len(fields) != 5:
                continue
            number, user, name, state, reason = (field.strip() for field in fields)
            if user == self.user and name == token and number.isascii() and number.isdecimal():
                live[number] = (state, reason or None, None, None)

        if job_id in live and state_code(live[job_id][0]) not in TERMINAL:
            return job_id, live[job_id]

        # A missing live job can still be finishing or awaiting accounting ingestion.
        options = [f"--jobs={job_id}"] if job_id else [f"--starttime={since[:10]}T00:00:00"]
        output = self.run(
            "sacct", "--noheader", "--parsable2", "--allocations", f"--user={self.user}", *options,
            "--format=JobIDRaw,User%128,JobName%128,Cluster%64,State%64,ExitCode",
        )
        history = {}
        for line in output.splitlines():
            fields = line.split("|")
            if len(fields) != 6:
                continue
            number, user, name, cluster, state, status = (field.strip() for field in fields)
            if (user, name, cluster) != (self.user, token, self.cluster) or not number.isascii() or not number.isdecimal():
                continue
            code, _, signal = status.partition(":")
            history[number] = (
                state, None, int(code) if code.isdecimal() else None,
                (int(signal) or None) if signal.isdecimal() else None,
            )
        jobs = {**history, **live}
        if not job_id:
            if len(jobs) != 1:
                return None
            job_id = next(iter(jobs))
        observation = jobs.get(job_id)
        if observation and state_code(observation[0]) in TERMINAL:
            recorded = history.get(job_id)
            # Wait for the terminal accounting row so the snapshot keeps the exit code.
            if recorded is None or state_code(recorded[0]) not in TERMINAL:
                return None
            observation = recorded
        return (job_id, observation) if observation else None

    def cancel(self, token, job_id):
        self.run("scancel", f"--user={self.user}", f"--job-name={token}", job_id)
