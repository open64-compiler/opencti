"""Offline tests for managed core grants, load admission and site configuration."""
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cti.api import APIError
from cti.dtm_hosts import Engine, Hosts, execution_arch, execution_backend, pressure, thresholds
from cti.dtm_probe import elf_arch
from cti.dtm_linux import LinuxHost
from cti.worker_profiles import LinuxProfile, LIMITS
from cti.dtm_pools import Inventory, policy, worker_limit, worker_limits

IMAGE = "sha256:" + "f"*64
TARGET = {"ssh": "builder", "engine": "a"*32}


class Admission(unittest.TestCase):
    def test_threads_share_a_core(self):
        from cti.dtm_probe import topology
        with patch("os.sched_getaffinity", create=True, return_value={0, 1, 2, 3}), patch(
                "builtins.open", side_effect=[StringIO(s) for s in ("0,2", "1,3", "0,2", "1,3")]):
            self.assertEqual(topology(), (4, 2))

    def test_runtime_selection(self):
        config = {"linux_hosts": {"a": {"host_id": "a"*64}}}
        self.assertEqual(execution_backend(config, "darwin"), "docker")
        self.assertEqual(execution_backend(config, "linux"), "linux")
        self.assertEqual(execution_backend({}, "linux"), "docker")
        self.assertEqual(execution_backend(dict(config, backend="docker"), "linux"), "docker")
        with self.assertRaises(ValueError):
            execution_backend(dict(config, backend="linux"), "darwin")
        profile = LinuxProfile("b"*64, "linux/amd64", LIMITS)
        for alias, path in [("-oBad", "/opt/dtm_process.py"), ("host", "/opt/a;bad/dtm_process.py")]:
            with self.assertRaises(ValueError):
                LinuxHost(profile, dict(host_id="a"*64, ssh=alias, script=path))

    def test_target_filter(self):
        test = {"id": "Regression/example", "options": {"CTI_TARGET_ARCH": {"value": "x86_64"}}}
        plan = {"platform": "linux/amd64", "tests": [test]}
        self.assertEqual(execution_arch(plan), "x86_64")
        with self.assertRaises(ValueError):
            execution_arch(dict(plan, platform="linux/riscv64"))
        for flag in ("--target=riscv64-linux-gnu", "-target aarch64-linux-gnu", "-m32"):
            test["options"]["CC_OPTIONS"] = {"value": flag}
            with self.assertRaises(ValueError):
                execution_arch(plan)

    def test_elf_targets(self):
        for machine, arch in [(62, "x86_64"), (183, "aarch64"), (243, "riscv64")]:
            header = b"\x7fELF\x02\x01" + bytes(12) + machine.to_bytes(2, "little")
            self.assertEqual(elf_arch(header), arch)
        with self.assertRaises(ValueError):
            elf_arch(b"\x7fELF\x01\x01")

    def test_grants(self):
        self.assertEqual([worker_limit(n, 80) for n in (1, 8, 18, 64, 128)], [1, 6, 14, 51, 102])
        samples = {"a": dict(at=time.time(), engine="first", cores=18, cpus=36),
                   "b": dict(at=time.time(), engine="second", cores=18, cpus=36)}
        state = {"machines": ["a", "b"], "grants": {"a": {"slots": 4, "expires": 0}}}
        self.assertEqual(worker_limits(state, samples, 80), {"a": 14, "b": 14})
        samples["b"]["engine"] = "first"
        self.assertEqual(worker_limits(state, samples, 80), {"a": 14, "b": 10})
        samples["a"].update(host_cores=8)
        samples["b"]["at"] -= 31
        self.assertEqual(worker_limits(state, samples, 80), {"a": 6, "b": 0})

    def test_default_and_ceiling(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "site.xml").write_text("<dTM><machine><host>a</host><os>Linux</os><arch>x86_64</arch>"
                "<cpus>1</cpus><service>native</service></machine><pool><name>Default</name><host>a</host></pool></dTM>")
            fleet = Mock()
            fleet.hosts.samples = {"a": dict(at=time.time(), engine="first", cores=128, cpus=256, idle=90)}
            fleet.faults = set()
            fleet.hosts.blocked.return_value = ""
            def command(action, revision, *args):
                return f"APPLIED%{revision}"
            inventory = Inventory(root, command, fleet, arch="x86_64")
            args = dict(reason="nightly", operation="first", revision=0, machine="a", expires=0)
            with self.assertRaises(ValueError):
                inventory.change("capacity-grants", dict(args, slots=103), "admin", [], [])
            inventory.change("capacity-grants", args, "admin", [], [])
            self.assertEqual(inventory.state["grants"]["a"]["slots"], 102)
            for bad in (0, -1, 101, True, "80"):
                with self.assertRaises(ValueError):
                    Inventory(root, command, fleet, arch="x86_64", capacity_percent=bad)

    def test_pressure(self):
        limits = thresholds(dict(min_idle=10, max_swap_used=80))
        sample = dict(idle=10, memory_mib=128, disk_mib=64, swap_used=80)
        self.assertFalse(pressure(sample, limits))
        for k, value in dict(idle=9, memory_mib=127, disk_mib=63, swap_used=81).items():
            self.assertTrue(pressure({**sample, k: value}, limits))
        for bad in ({"min_idle": True}, {"max_swap_used": 101}, {"extra": 0}):
            with self.assertRaises(ValueError):
                thresholds(bad)

    def test_targets(self):
        for bad in (None, dict(TARGET, ssh="user@-bad"), dict(TARGET, ssh="a/b"), dict(TARGET, engine="")):
            with self.assertRaises(ValueError):
                Hosts(Engine(IMAGE), {"ssh_hosts": {"a": bad}})
        with self.assertRaises(ValueError):
            Hosts(Engine(IMAGE), {"ssh_hosts": {"a": TARGET, "b": TARGET}})
        hosts = Hosts(Engine(IMAGE), {"ssh_hosts": {"a": TARGET}})
        with self.assertRaises(ValueError):
            hosts.probe({"profiles": {"a": 1, "b": 1}})

    def test_remote_image_identity(self):
        remote_id = "sha256:" + "b" * 64
        target = dict(TARGET, image=remote_id)
        engine = Engine(IMAGE, target, platform="linux/amd64")
        self.assertEqual(engine.image, remote_id)
        hosts = Hosts(Engine(IMAGE, platform="linux/amd64"), {"ssh_hosts": {"a": target}})
        self.assertEqual(hosts.engine("a", LIMITS).plan_image, IMAGE)
        with self.assertRaises(ValueError):
            Engine(IMAGE, dict(TARGET, image="gcc:latest"))
        config = {"Env": ["PATH=/usr/bin:/bin"]}
        rootfs = {"Type": "layers", "Layers": ["sha256:" + "c" * 64]}
        remote = {"Config": config, "RootFS": rootfs}
        with patch.object(Engine, "require_local"), patch.object(Engine, "image_metadata", side_effect=[remote, remote]):
            engine.verify_image()
        for changed in (dict(remote, Config={"Env": ["PATH=/other"]}),
                        dict(remote, RootFS={"Type": "layers", "Layers": ["sha256:" + "d" * 64]})):
            with patch.object(Engine, "require_local"), patch.object(Engine, "image_metadata", side_effect=[remote, changed]):
                with self.assertRaises(ValueError):
                    engine.verify_image()

    def test_exclusive_reservation_and_gpu_claims(self):
        from cti.dtm_gpu import GpuScheduler
        from cti.dtm_reservations import Reservations

        with TemporaryDirectory() as directory:
            controller = Mock(root=Path(directory), direct=True, users={"user"}, jobs={})
            profiles = {"gcc": 8, "cuda": 8, "other": 8}
            controller.config = {"performance_hosts": ["gcc"],
                                 "linux_hosts": {k: {"host_id": k} for k in profiles}}
            controller.hardware.members = {"gcc": "host", "cuda": "host", "other": "spare"}
            controller.fleet.hosts.samples = {}
            controller.fleet.hosts.blocked.return_value = False
            controller.fleet.faults = set()
            controller.command.return_value = "HELD%"
            controller.inventory.unavailable = {"gcc"}
            controller.inventory.healthy_until = time.time() + 60
            expiry = time.time() + 20
            controller.inventory.state = {"profiles": profiles, "machines": dict.fromkeys(profiles, "enabled"),
                                          "grants": {"gcc": {"slots": 1, "expires": expiry}},
                                          "policies": {"user": {"pools": ["Build"]}}, "pools": {"Build": ["gcc"]}}
            claims = {"uuid": {"machine": "cuda", "state": "queued"}}
            controller.gpu.claims.return_value = claims
            leases = controller.reservations = Reservations(controller)
            request = dict(operation="perf", machine="gcc", wait_seconds=30, duration_seconds=60, reason="test")
            with self.assertRaises(APIError):
                leases.change("reservations", request, "user", False)
            controller.inventory.unavailable.clear()
            row = leases.change("reservations", request, "user", False)
            self.assertEqual(leases.blocked, {"gcc", "cuda"})
            self.assertEqual(row["state"], "waiting")
            # Allow the prior GPU claim to obtain its shared CPU slot.
            controller.command.assert_not_called()
            claims["uuid"]["state"] = "running"
            leases.tick(force=True)
            controller.command.assert_called_once_with("HOLD", "cuda", "gcc")
            self.assertEqual(row["state"], "waiting")
            claims.clear()
            leases.tick(force=True)
            self.assertEqual(row["state"], "active")
            self.assertEqual(row["expires"], expiry)
            # An active host lock also stops a new GPU job before a hardware probe.
            controller.inventory.state["grants"]["cuda"] = {"slots": 1, "expires": expiry}
            controller.fleet.hosts.samples["cuda"] = {"engine": "cuda", "at": time.time()}
            gpu = Mock(m=controller)
            gpu.prepare_frontend.return_value = True
            gpu.eligible.return_value = [("Build", "cuda")]
            job = {}
            GpuScheduler.admit(gpu, job)
            gpu.bind.assert_not_called()
            controller.hardware.gpu.assert_not_called()
            self.assertIn("queue_reason", job)
            leases.change("reservations/perf/release", {}, "user", False)
            controller.command.assert_called_with("HOLD")
            controller.inventory.unavailable.add("cuda")
            GpuScheduler.admit(gpu, job)
            controller.hardware.gpu.assert_not_called()

    def test_recovery_never_sends_another_unit(self):
        from cti.dtm_linux import LinuxMailbox
        from cti.store import sha256
        host = Mock(expected={"host_id": "a"*64, "toolchain": "b"*64})
        owner = "1"*32
        binding = dict(process=owner, owner=owner, engine="a"*64, linux_toolchain="b"*64, offline_seconds=10)
        box = LinuxMailbox(host, owner)
        box.validate(binding)
        for key in ("process", "owner", "engine", "linux_toolchain", "offline_seconds"):
            with self.assertRaises(ValueError):
                box.validate({**binding, key: None})
        box.collect_only = True
        box.send(b"expected batch")
        box.exchange(False)
        host.call.assert_called_once_with("exchange", owner, offset=0, digest=sha256(b"expected batch"), payload=b"")

    def test_recovery_rejects_missing_or_changed_batch(self):
        from io import BytesIO
        from cti.dtm_process import exchange, digest
        with TemporaryDirectory() as directory, patch("sys.stdin", buffer=BytesIO()):
            root = Path(directory)
            (root / "channel").mkdir()
            target = root / "channel/1.in"
            request = dict(offset=0, digest=digest(b"expected batch"))
            with self.assertRaises(ValueError):
                exchange(root, request)
            self.assertFalse(target.exists())
            target.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                exchange(root, request)
            self.assertEqual(target.read_bytes(), b"changed")

    def test_unstarted_requires_consistent_staging(self):
        from cti.dtm_managed import Managed
        from cti.dtm_worker import ASSIGNMENT, GROUP
        from cti.dtm_pools import save
        from cti.ingest import row
        from cti.store import Store

        with TemporaryDirectory() as directory:
            work = Path(directory)
            unit = work / "units/1"
            unit.mkdir(parents=True)
            (work / "TMmsgs").mkdir()
            entry = dict(unit="Regression/simple", plan_id="a"*64, run_key="child")
            task = dict(entry, state="queued", identity="7:1:Regression/simple")
            job = dict(group="7", plan="b"*64, tasks={"1": task})
            manifest = dict(schema=GROUP, group="7", parent_plan_id=job["plan"], tasks={"1": entry})
            save(work / "dtm-group.json", manifest)
            child = Store.create(unit / "state")
            binding = dict(entry, group="7", task="1", parent_plan_id=job["plan"])
            child.commit(ASSIGNMENT, [row("annotation", [ASSIGNMENT], binding)])
            self.assertTrue(Managed.unstarted(work, job, "1"))
            for marker in ("allocation.json", "receipt.json", "returned.json", "dispatch.lock"):
                (unit / marker).touch()
                self.assertFalse(Managed.unstarted(work, job, "1"))
                (unit / marker).unlink()
            task["machine"] = "a"
            self.assertFalse(Managed.unstarted(work, job, "1"))
            del task["machine"]
            task["run_key"] = "different"
            self.assertFalse(Managed.unstarted(work, job, "1"))
            task["run_key"] = "child"
            (work / "TMmsgs/dtm_cancel.1").touch()
            self.assertFalse(Managed.unstarted(work, job, "1"))
            job["cancel_requested"] = True
            self.assertTrue(Managed.unstarted(work, job, "1"))
            (work / "dtm-group.json").unlink()
            self.assertFalse(Managed.unstarted(work, job, "1"))

    def test_queue_recovery_permission_and_withdrawal(self):
        from cti.dtm_managed import Managed
        with TemporaryDirectory() as directory:
            controller = Mock(users={"tester"}, journal=Path(directory) / "jobs.json")
            task = dict(unit="Regression/example", state="queued")
            job = dict(owner="tester", state="unknown", resume_unstarted=True, resume_pending=True, tasks={"1": task},
                       pool="Default", priority=3, plan="c"*64)
            controller.jobs = {"test": job}
            Managed.cancel(controller, job)
            self.assertTrue(job["cancel_requested"])
            self.assertNotIn("resume_pending", job)
            self.assertEqual(job["state"], "unknown")
            controller.command.assert_not_called()
            job.update(cancel_requested=False, resume_pending=True)
            controller.users.clear()
            Managed.resume_queue(controller, job, [task])
            self.assertEqual(job["state"], "incomplete")
            self.assertTrue(task["retryable"])
            controller.command.assert_not_called()

    def test_priority(self):
        data = dict(priority=9000, max_priority=9999, pools=["Default"], default_pool="Default", slots=102)
        self.assertEqual(policy(data, {"Default"}), data)
        for bad in (dict(priority=-1), dict(max_priority=8999), dict(priority=True), dict(pools=["unknown"])):
            with self.assertRaises(ValueError):
                policy({**data, **bad}, {"Default"})


if __name__ == "__main__":
    unittest.main()
