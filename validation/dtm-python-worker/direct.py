"""Run an isolated native Linux dTM acceptance with one local host or two approved hosts."""
import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

from managed import ROOT, Store, make_server, packet, save
from cti.dtm_hosts import ARCH
from cti.dtm_linux import LinuxHost
from cti.worker_profiles import LinuxProfile, LIMITS
from cti.snapshots import archive_entries, Entry, pack


def wrapper_packet(*, mismatch=False, discover=False):
    from p2 import wrappers

    entries = archive_entries(wrappers())
    entries["groups/ScriptSuites/Check/tmconfig"] = Entry(0o644,
        b'UNIT_DRIVER=script-driver.pl\nSCRIPT_TEST_INVOKER=./invoke\nTESTS="alpha.txt beta.txt"\n'
        b'SCRIPT_TEST_COLLECTION_HOOK=/tmp/opencti/input/dependencies/collect.sh\n'
        b'OUTPUT_COMPARE=true\nRUN_TESTS_PAD_OUTPUT=false\nRUN_TESTS_CHECK_EXIT=true\n')
    app = "groups/Applications/Build/"
    entries[app + "tmconfig"] = Entry(0o644, b"UNIT_DRIVER=application.pl\nCC=/usr/bin/gcc\n"
        b"APPLICATION_SETUP_HOOKS=/tmp/opencti/input/dependencies/setup.sh\n")
    entries["dependencies/setup.sh"] = Entry(0o755, b'#!/bin/sh\ntest "$1" = Applications/Build && touch "$2/ready"\n')
    make = entries[app + "Src/Makefile"]
    entries[app + "Src/Makefile"] = Entry(0o644, make.data.replace(b"/usr/bin/gcc", b"test -f ready && $(CC)"))
    if discover:
        config = "groups/ScriptSuites/Check/tmconfig"
        entries[config] = Entry(0o644, entries[config].data.replace(b'TESTS="alpha.txt beta.txt"', b''))
        entries["dependencies/collect.sh"] = Entry(0o755, b'#!/bin/sh\ntest -z "$DUMMY_SECRET" && ls *.txt\n')
    if mismatch:
        entries["dependencies/collect.sh"] = Entry(0o755, b"#!/bin/sh\necho unapproved.txt\n")
        entries["run.opt"] = Entry(0o644, b'export SELECTIONS="ScriptSuites/Check"\nexport DATA_MODE=\n')
    return pack(entries)


def check(root, targets=None, *, wrappers=False, offline=0):
    if targets is None:
        probe = json.loads(subprocess.check_output(
            ["/usr/bin/python3", "-I", "-B", ROOT / "cti/dtm_process.py", "probe"]))
        targets = {"platform": probe["platform"], "linux_toolchain": probe["toolchain"],
                   "linux_hosts": {"a": {"host_id": probe["host_id"]}}}
    else:
        assert set(targets) == {"platform", "linux_toolchain", "linux_hosts"}
        assert set(targets["linux_hosts"]) == {"a", "b"}
        assert len({h["host_id"] for h in targets["linux_hosts"].values()}) == 2
    platform, toolchain, hosts = targets["platform"], targets["linux_toolchain"], targets["linux_hosts"]
    profile = LinuxProfile(toolchain, platform, LIMITS)
    samples = {h: LinuxHost(profile, spec).sample() for h, spec in hosts.items()}
    assert len(hosts) == 2 or samples["a"]["cores"] >= 3
    store = Store.create(root / "results")
    spool = root / "pool"
    spool.mkdir(mode=0o700)
    admin, client = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    archive = root / "test.tar"
    archive.write_bytes(packet(platform, physical=len(hosts) == 2))
    tm = [sys.executable, "-B", ROOT / "bin/TM.py", "--state-dir", store.root]
    plan = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--linux-toolchain", toolchain]))
    assert plan["image_id"] is None and plan["linux_toolchain"] == toolchain
    plan = plan["plan_id"]
    # Pin operator-approved negative controls for architectures absent from
    # this native pool. They must be rejected before any task is dispatched.
    unsupported = {}
    for index, other in enumerate(sorted(ARCH)):
        if other == platform:
            continue
        name = "unsupported-" + other.split("/")[1]
        other_archive = root / (name + ".tar")
        other_archive.write_bytes(packet(other))
        negative = json.loads(subprocess.check_output(
            [*tm, "plan", "--archive", other_archive, "--linux-toolchain", f"{index + 1:064x}"]))
        assert negative["platform"] == other and negative["image_id"] is None
        unsupported[name] = negative["plan_id"]
    approved = [plan, *unsupported.values()]
    if wrappers:
        archive.write_bytes(wrapper_packet())
        wrapped = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--linux-toolchain",
                                                       toolchain, "--wrapper-platform", platform]))["plan_id"]
        if len(hosts) == 1:
            raw = wrapper_packet(discover=True)
            archive.write_bytes(raw)
            discover = [*tm, "plan", "--archive", archive, "--linux-toolchain", toolchain, "--wrapper-platform", platform]
            for flags in ([], ["--reviewed-collector-sha256", "0" * 64]):
                rejected = subprocess.run([*discover, *flags], capture_output=True)
                assert rejected.returncode and b"review" in (rejected.stderr + rejected.stdout).lower(), rejected
            for script, code in [(b"echo alpha.txt alpha.txt", "linux_script_selection"),
                                 (b"head -c 9000 /dev/zero", "collector_failed"),
                                 (b"exit 2", "collector_failed")]:
                entries = archive_entries(raw)
                entries["dependencies/collect.sh"] = Entry(0o755, b"#!/bin/sh\n" + script + b"\n")
                invalid = pack(entries)
                archive.write_bytes(invalid)
                result = subprocess.run([*discover, "--reviewed-collector-sha256", sha256(invalid).hexdigest()],
                                        capture_output=True)
                assert result.returncode and json.loads(result.stderr)["error"]["code"] == code, result
            archive.write_bytes(raw)
            reviewed = json.loads(subprocess.check_output(
                [*discover, "--reviewed-collector-sha256", sha256(raw).hexdigest()],
                env=dict(os.environ, DUMMY_SECRET="must-not-reach-hook")))
            assert len(reviewed["tests"]) == 3 and reviewed["plan_id"] != wrapped
            wrapped = reviewed["plan_id"]
            print("PASS reviewed Linux discovery, digest check and environment isolation", flush=True)
        approved.append(wrapped)
        archive.write_bytes(wrapper_packet(mismatch=True))
        negative = json.loads(subprocess.check_output([*tm, "plan", "--archive", archive, "--linux-toolchain",
                                                        toolchain, "--wrapper-platform", platform]))["plan_id"]
        approved.append(negative)
    save(spool / "config.json", dict(targets, approved_plans=approved, offline_seconds=offline,
         admin=dict(actor="admin", token=admin), client=dict(actor="user", token=client)))
    machines = "".join(f"<machine><host>{h}</host><os>Linux</os><arch>{ARCH[platform]}</arch>"
                       "<cpus>1</cpus><service>native</service></machine>" for h in hosts)
    members = "".join(f"<host>{h}</host>" for h in hosts)
    (spool / "site.xml").write_text(f"<dTM>{machines}<pool><name>Default</name>{members}</pool></dTM>")

    def request(route="pools", body=None, token=admin, status=200):
        http = HTTPConnection("127.0.0.1", port, timeout=60)
        http.request("GET" if body is None else "POST", "/v1/dtm/" + route,
                     None if body is None else json.dumps(body),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = http.getresponse()
        result = json.load(response)
        http.close()
        assert response.status == status, (route, result)
        return result.get("data")

    def change(path, **values):
        return request(path, dict(values, reason="acceptance", revision=request()["revision"],
                                  operation=secrets.token_hex(12)))

    def wait(key, ready):
        until = time.monotonic() + 150
        while time.monotonic() < until:
            job = request("jobs/" + key)
            if ready(job):
                return job
            if job["state"] in ("failed", "incomplete", "unknown", "completed"):
                for log in (spool / job["ticket"]).glob("units/*/dispatch.log"):
                    print(log.read_text(), flush=True)
                raise AssertionError(job)
            time.sleep(.1)
        raise AssertionError(key)

    for iteration in range(2):
        with make_server(0, store.root, dtm_pool_root=spool) as server:
            port = server.server_address[1]
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                assert request()["backend"] == "linux"
                if iteration:
                    assert request("jobs/original") == original
                    assert request("jobs/cancel")["state"] == "cancelled"
                    break
                request("jobs", dict(plan="f"*64, run_key="unapproved"), client, 403)
                for h in hosts:
                    change("capacity-grants", machine=h, slots=2//len(hosts), expires=0)
                    change("machines/" + h + "/enable")
                for name, identifier in unsupported.items():
                    request("jobs", dict(plan=identifier, run_key=name), client, 409)
                assert not request()["jobs"]
                print("Unavailable native architectures rejected before dispatch", flush=True)
                print("Host probes, plan approval and Java admission passed", flush=True)
                if wrappers:
                    request("jobs", dict(plan=wrapped, run_key="wrappers"), client)
                    done = wait("wrappers", lambda j: j["state"] == "completed")
                    assert done["totals"] == [3, 3, 0], done
                    print("Direct Linux setup hook, Makefile application and two script cases passed", flush=True)
                    request("jobs", dict(plan=negative, run_key="mismatch"), client)
                    rejected = wait("mismatch", lambda j: j["state"] == "completed")
                    assert rejected["totals"] == [2, 0, 2], rejected
                    assert all(a["tag"] == "PreRunHookError" for a in rejected["tasks"]["1"]["attempts"]), rejected
                    print("Collector membership mismatch rejected before either invoker ran", flush=True)
                run = [*tm, "run", "--provider", "java-dtm", "--dtm-port", str(port), "--plan", plan]
                result = subprocess.run([*run, "--run-key", "original"], stdout=subprocess.PIPE, timeout=180,
                                        env={**os.environ, "OPENCTI_DTM_TOKEN": client})
                original = wait("original", lambda j: j["state"] == "completed")
                assert result.returncode == 1 and json.loads(result.stdout) == original
                assert original["totals"] == [2, 1, 1]
                tasks = list(original["tasks"].values())
                assert {t["machine"] for t in tasks} == set(hosts)
                assert len({t["endpoint"]["process"] for t in tasks}) == 2
                assert len({(t["machine"], t["endpoint"]["worker_pid"]) for t in tasks}) == 2
                assert all("container" not in t["endpoint"] and t["transfer_sha256"] for t in tasks)
                cases = [json.loads((spool / original["ticket"] / "units" / tid / "transfer.json").read_bytes())
                         ["cases"][0] for tid in original["tasks"]]
                overlap = min(c["ended_ns"] for c in cases) - max(c["started_ns"] for c in cases)
                assert overlap > 0 and all(c["files"]["evidence.tar"]["size"] for c in cases)
                print(f"Two direct units overlapped for {overlap//1000000} ms, evidence verified", flush=True)
                request("jobs", dict(plan=plan, run_key="cancel"), client)
                def running(j):
                    path = spool / j["ticket"] / "units/1/phase.json"
                    if not path.exists():
                        return False
                    phase = json.loads(path.read_bytes())
                    return phase["phase"] == "run" and phase["state"] == "running"
                wait("cancel", running)
                request("jobs/cancel/cancel", {}, client)
                cancelled = wait("cancel", lambda j: j["state"] == "cancelled")
                assert cancelled["tasks"]["1"]["dispatch"] == 5
                request("jobs", dict(plan=plan, run_key="repeat"), client)
                repeated = wait("repeat", lambda j: j["state"] == "completed")
                assert repeated["totals"] == original["totals"]
                assert repeated["tasks"]["2"]["attempts"][0]["tag"] == "DiffPgmOut"
                assert repeated["tasks"]["2"]["endpoint"]["process"] != tasks[1]["endpoint"]["process"]
                assert not any(m["processes"] for m in request()["machines"].values())
            finally:
                server.shutdown()
    print("Direct Linux cancellation, pinned failure re-execution, cleanup and restart passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", type=Path, help="Execute on two approved Linux machines")
    parser.add_argument("--wrappers", action="store_true", help="Include trusted Make and script fixtures")
    parser.add_argument("--offline-seconds", type=int, default=0)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled")
    with TemporaryDirectory(prefix="direct-dtm-") as directory:
        check(Path(directory).resolve(), json.loads(args.targets.read_bytes()) if args.targets else None,
              wrappers=args.wrappers, offline=args.offline_seconds)
