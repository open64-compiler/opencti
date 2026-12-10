"""Exercise H20 cancellation and replay locally, with only Slurm and GPU tools simulated."""

import base64
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cti.execution_providers import WebQueueProvider
from cti.ingest import ROOT
from cti.launch_h20 import H20Launch
from cti.remote_gpu import RemoteGpu, SOURCE
from cti.store import Store, atomic_write, canonical, sha256
from cti.test_launcher import QUEUE, TestLauncher
from tools.cti_reservation.protocol import RequestError, error_response
from tools.cti_reservation.service import Service
from tools.cti_reservation.slurm import Slurm

CANCEL = "CUDA/Acceptance/cancel"
MISMATCH = "CUDA/Acceptance/mismatch"
PASS = "CUDA/Acceptance/pass"
MASTER = b"expected output\n"


def script(path, contents):
    path.write_text("#!/bin/sh\nset -eu\n" + contents)
    path.chmod(0o700)


def read_objects(store, manifest):
    return {entry["path"]: store.read_object(entry["sha256"]) for entry in manifest["data"]["entries"]}


class LocalGateway:
    """Use the production reservation journal and staging worker via local IPC."""

    def __init__(self, service):
        self.service = service

    def request(self, request):
        try:
            return self.service.request(request)
        except RequestError as exc:
            return error_response(exc.code, str(exc))

    def transfer(self, plan, action, *args, data=b""):
        result = subprocess.run([sys.executable, "-B", str(SOURCE), action, plan["staging"],
                                 plan["reservation_id"], *args], input=data, capture_output=True, timeout=10)
        if result.returncode:
            raise AssertionError(result.stderr.decode())
        return result.stdout


class LocalSlurm:
    """Implement scheduler command responses while launching real local process groups."""

    def __init__(self, bin_dir):
        self.bin_dir = bin_dir
        self.jobs = {}
        self.cancellations = []

    def shell(self, slurm, utility, *args, script=None):
        if utility == "sbatch":
            token = next(arg.split("=", 1)[1] for arg in args if arg.startswith("--job-name="))
            work = Path(next(arg.split("=", 1)[1] for arg in args if arg.startswith("--chdir=")))
            job_id = str(len(self.jobs) + 41)
            env = {**os.environ, "PATH": os.pathsep.join([str(self.bin_dir), str(Path(sys.executable).parent),
                                                       "/usr/bin", "/bin"]),
                   "SLURM_JOB_ID": job_id, "SLURMD_NODENAME": "fixture-node",
                   "SLURM_JOB_GPUS": "0,1,2,3,4,5,6,7", "CUDA_VISIBLE_DEVICES": "0,1,2,3,4,5,6,7"}
            with ((work / f"slurm-{job_id}.out").open("wb") as out,
                  (work / f"slurm-{job_id}.err").open("wb") as err):
                process = subprocess.Popen(["/bin/sh", "-c", script], cwd=work, env=env,
                                           stdout=out, stderr=err, start_new_session=True)
            self.jobs[job_id] = (token, process)
            return f"{job_id};{slurm.cluster}"
        if utility == "scancel":
            user_arg, name_arg, job_id = args
            token, process = self.jobs[job_id]
            assert (user_arg, name_arg) == (f"--user={slurm.user}", f"--name={token}")
            assert process.poll() is None
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
            self.cancellations.append(job_id)
            return ""
        output = []
        for job_id, (token, process) in self.jobs.items():
            status = process.poll()
            if utility == "squeue" and status is None:
                output.append(f"{job_id}|{slurm.user}|{token}|RUNNING|None")
            elif utility == "sacct" and status is not None:
                state = "CANCELLED" if job_id in self.cancellations else "COMPLETED" if status == 0 else "FAILED"
                output.append(f"{job_id}|{slurm.user}|{token}|{slurm.cluster}|{state}|{max(status, 0)}:{max(-status, 0)}")
        assert utility in {"squeue", "sacct"}
        return "\n".join(output)

    def close(self):
        for _, process in self.jobs.values():
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)


class SlurmAcceptance(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "source"
        self.staging = self.root / "staging"
        bin_dir = self.root / "bin"
        for directory in (self.source, self.staging, bin_dir):
            directory.mkdir()
        self.store = Store.create(self.root / "store")
        script(bin_dir / "nvcc", "printf 'fixture CUDA version\n'\n")
        # The worker runs its actual node, count and capability checks.
        inventory = "".join(f"NVIDIA H20, fixture-{index}, 9.0, fixture\n" for index in range(8))
        script(bin_dir / "nvidia-smi", f"cat <<'EOF'\n{inventory}EOF\n")
        (self.source / "expected.out").write_bytes(MASTER)
        script(self.source / "run.sh", """
case "$1" in
    cancel)
        printf 'ready for cancellation\n' | tee available.out
        exec sleep 30
        ;;
    mismatch) printf 'observed output\n' > available.out ;;
    pass) cp expected.out available.out ;;
esac
diff -u -L expected.out -L available.out expected.out available.out > compare.results
""")
        conf = self.root / "reservations.json"
        conf.write_bytes(canonical({"profiles": {"fixture": {
            "cluster": "fixture", "partition": "fixture", "node": "fixture-node",
            "staging_root": str(self.staging), "max_time_minutes": 2,
        }}}))
        self.service = Service(conf, self.root / "gateway")
        self.addCleanup(self.service.db.close)
        self.slurm = LocalSlurm(bin_dir)
        self.addCleanup(self.slurm.close)
        run = patch.object(Slurm, "run", autospec=True, side_effect=self.slurm.shell)
        run.start()
        self.addCleanup(run.stop)
        gateway = LocalGateway(self.service)
        self.remote = RemoteGpu(self.store, lambda host: gateway)
        launch = self.root / "launch.json"
        atomic_write(launch, canonical({
            "schema": "opencti.h20-launch/v1",
            "machines": {"fixture": {"label": "Fixture H20", "host": "fixture",
                                     "node": "fixture-node", "profile": "fixture",
                                     "staging": str(self.staging), "minutes": 2,
                                     "toolchains": {"fixture": {"label": "Fixture CUDA", "nvcc": str(bin_dir / "nvcc")}}}},
            "tests": {test: {"source": str(self.source), "entry": "run.sh",
                              "inputs": ["run.sh", "expected.out"], "baseline_inputs": ["expected.out"],
                              "argv": [test.rsplit("/", 1)[-1]],
                              "artifacts": ["available.out"], "targets": {"fixture": ["fixture"]}}
                      for test in (CANCEL, MISMATCH, PASS)},
        }), mode=0o600)
        with patch.object(TestLauncher, "work"):
            self.launcher = TestLauncher(ROOT, self.store, [self.store], {}, h20=H20Launch(launch),
                                         remote=self.remote)
        self.addCleanup(self.launcher.close)
        self.provider = WebQueueProvider("slurm", QUEUE, self.launcher)

    def submit(self, ticket, *tests):
        selection = {"request_id": ticket, "machine": "fixture", "compiler": "fixture", "tests": list(tests)}
        job = self.provider.submit(selection)
        self.assertEqual(job, self.provider.submit(selection))
        return job

    def work(self, reservation):
        return self.staging / ("phase5-" + reservation)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.02)
        self.fail("local fixture did not reach its expected state")

    def retained(self, key):
        _, attempt, plan = self.remote.records_for(key)
        manifest, = [record for record in self.store.records() if record["kind"] == "manifest"
                     and record["key"] == attempt["key"]]
        collection, = [record for record in self.store.records() if record["kind"] == "collection"
                       and record["key"] == attempt["key"]]
        self.assertEqual(len(attempt["key"]), 4)
        self.assertEqual(manifest["data"]["state"], "verified")
        self.assertEqual(collection["data"], {"state": "acknowledged", "manifest_version": manifest["version"]})
        return attempt, manifest, plan

    def test_cancel_queued_and_executing_then_collect_partial_output(self):
        queued = "1" * 32
        self.assertEqual(self.submit(queued, CANCEL)["state"], "queued")
        self.assertEqual(self.provider.cancel(queued)["state"], "cancelling")
        self.launcher.work_once(QUEUE)
        self.assertEqual(self.provider.query(queued)["state"], "cancelled")
        self.assertEqual(self.provider.collect(queued)["state"], "unavailable")
        self.assertFalse(self.service.rows())
        self.assertFalse(self.slurm.jobs)

        active = "2" * 32
        self.submit(active, CANCEL)
        self.launcher.work_once(QUEUE)
        key = self.launcher.status(active)["jobs"][0]["run_key"]
        _, _, plan = self.remote.records_for(key)
        reservation = plan["reservation_id"]
        self.service.advance("fixture", reservation)
        job_id, = self.slurm.jobs
        output = self.work(reservation) / f"slurm-{job_id}.out"
        self.wait_for(lambda: b"ready for cancellation\n" in output.read_bytes())
        self.launcher.work_once(QUEUE)
        self.assertEqual(self.provider.query(active)["state"], "running")
        self.assertEqual(self.provider.cancel(active)["state"], "cancelling")
        self.launcher.work_once(QUEUE)
        self.assertEqual(self.provider.cancel(active)["state"], "cancelling")
        self.assertEqual(self.provider.collect(active)["state"], "pending")
        self.assertEqual(self.remote.status(key)["reservation"]["allocation"], "held")
        self.assertFalse(self.slurm.cancellations)
        self.service.advance("fixture", reservation)
        self.launcher.work_once(QUEUE)
        self.assertEqual(self.provider.query(active)["state"], "cancelling")
        self.service.advance("fixture", reservation)  # Terminal accounting follows the signal.
        self.launcher.work_once(QUEUE)
        self.assertEqual(self.slurm.cancellations, [job_id])
        self.assertEqual(self.provider.query(active)["state"], "cancelled")
        receipt = self.provider.collect(active)
        self.assertEqual(receipt, self.provider.collect(active))
        case, = receipt["children"][0]["attempts"]
        self.assertEqual((case["test"], case["verdict"], case["evidence"]), (CANCEL, "cancelled", "verified"))
        attempt, manifest, _ = self.retained(key)
        files = read_objects(self.store, manifest)
        self.assertEqual(attempt["data"]["raw_tag"], "RemoteCancelled")
        self.assertEqual(json.loads(files["reservation.json"])["slurm"]["signal"], signal.SIGTERM)
        self.assertIn(b"ready for cancellation\n", files["stdout.log"])
        self.assertEqual(files["available.out"], b"ready for cancellation\n")
        self.assertNotIn("result.json", files)
        self.assertNotIn("compare.results", files)
        self.remote.cleanup(key)
        self.assertFalse(self.work(reservation).exists())
        self.assertEqual(files, read_objects(self.store, manifest))

        followup = "4" * 32
        self.submit(followup, PASS)
        self.launcher.work_once(QUEUE)
        followup_key = self.launcher.status(followup)["jobs"][0]["run_key"]
        self.settle([followup_key])
        self.launcher.work_once(QUEUE)
        followup_case, = self.provider.collect(followup)["children"][0]["attempts"]
        self.assertEqual(followup_case["verdict"], "passed")
        self.assertEqual(len(self.slurm.jobs), 2)
        self.assertEqual(self.slurm.cancellations, [job_id])

    def settle(self, keys):
        for key in keys:
            _, _, plan = self.remote.records_for(key)
            reservation = plan["reservation_id"]
            self.service.advance("fixture", reservation)
            _, (_, process) = next(reversed(self.slurm.jobs.items()))
            process.wait(timeout=10)
            self.service.advance("fixture", reservation)

    def test_replay_failure_twice_from_the_retained_per_test_packet(self):
        ticket = "3" * 32
        selection = self.submit(ticket, MISMATCH, PASS)
        self.assertEqual({tuple(item["tests"]) for item in selection["children"]}, {(MISMATCH,), (PASS,)})
        self.launcher.work_once(QUEUE)
        runs = {job["tests"][0]: job["run_key"] for job in self.launcher.status(ticket)["jobs"]}
        with self.assertRaisesRegex(ValueError, "replay requires verified retained evidence"):
            self.remote.replay(runs[MISMATCH], "too-early")
        self.settle(runs.values())
        self.launcher.work_once(QUEUE)
        receipts = self.provider.collect(ticket)
        self.assertEqual(receipts["state"], "verified")
        self.assertEqual({(attempt["test"], attempt["verdict"])
                          for child in receipts["children"] for attempt in child["attempts"]},
                         {(MISMATCH, "failed"), (PASS, "passed")})
        key = runs[MISMATCH]
        original, manifest, plan = self.retained(key)
        files = read_objects(self.store, manifest)
        packet_bytes = self.store.read_object(plan["packet_sha256"])
        packet = json.loads(packet_bytes)
        self.assertEqual(base64.b64decode(packet["files"]["expected.out"]["data"]), MASTER)
        self.assertEqual(packet["replay"]["baselines"], ["expected.out"])
        self.assertEqual(packet["replay"]["required"]["expected.out"]["sha256"], sha256(MASTER))
        self.assertTrue(packet["files"]["run.sh"]["executable"])
        self.assertEqual(original["data"]["raw_tag"], "DiffPgmOut")
        self.assertEqual(files["available.out"], b"observed output\n")
        self.assertIn(b"-expected output\n+observed output\n", files["compare.results"])

        self.remote.cleanup(key)
        self.remote.cleanup(runs[PASS])
        shutil.rmtree(self.source)
        self.assertFalse(list(self.staging.iterdir()))
        reservations = {plan["reservation_id"]}
        for replay_key in ("replay-a", "replay-b"):
            replay = self.remote.replay(key, replay_key)
            self.assertNotIn(replay["reservation_id"], reservations)
            reservations.add(replay["reservation_id"])
            for name in ("packet_sha256", "launcher_sha256", "test"):
                self.assertEqual(replay[name], plan[name])
            self.assertEqual(replay["replay_of"], key)
            self.remote.advance(replay_key, "submit")
            self.settle([replay_key])
            result = self.remote.advance(replay_key, "poll")
            self.assertEqual((result["verdict"], result["tag"]), ("failed", "DiffPgmOut"))
            _, copy, _ = self.retained(replay_key)
            copy_files = read_objects(self.store, copy)
            self.assertEqual(copy_files["compare.results"], files["compare.results"])
            self.assertEqual(copy_files["available.out"], files["available.out"])
            work = self.work(replay["reservation_id"])
            self.assertEqual((work / "payload/expected.out").read_bytes(), MASTER)
            self.assertEqual((work / "packet.json").read_bytes(), packet_bytes)
            self.assertEqual(sha256((work / "worker.py").read_bytes()), plan["launcher_sha256"])
            if replay_key == "replay-a":
                (work / "payload/expected.out").write_bytes(b"local debug edit\n")
        self.assertEqual(len(self.slurm.jobs), 4)
        self.assertEqual(self.store.read_object(plan["packet_sha256"]), packet_bytes)
        self.assertEqual(self.retained(key)[1], manifest)
        self.assertEqual(read_objects(self.store, manifest), files)


if __name__ == "__main__":
    unittest.main()
