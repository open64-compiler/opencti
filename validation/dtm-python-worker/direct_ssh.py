"""Real OpenSSH to an ephemeral, key-only loopback fixture. No site SSH configuration."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import asyncssh

from managed import packet, Store
from cti.dtm_hosts import Engine
from cti.dtm_linux import LinuxHost, Process
from cti.native_catalog import resolve_plan
from cti.dtm_managed import allocation, launch, collect
from cti.dtm_worker import stage_group
from cti.worker_profiles import LinuxProfile, LIMITS
from cti.config import ResourcePolicy


def verify(root, probe):
    platform, toolchain = probe["platform"], probe["toolchain"]
    profile = LinuxProfile(toolchain, platform, LIMITS)
    host = LinuxHost(profile, dict(host_id=probe["host_id"], ssh="dtm-loopback", script="/src/cti/dtm_process.py"))
    assert host.sample()["engine"] == probe["host_id"]
    store = Store.create(root / "store")
    plan = resolve_plan(store, packet(platform, units=["Regression/First"]), None, native_only=True,
                        regression_only=True, linux_toolchain=toolchain, resource_policy=ResourcePolicy({}))
    work = root / "job"
    tasks = stage_group(store, plan["id"], "1", work)["tasks"]
    task = tasks["1"]
    endpoint = Process(host, "worker", profile, mailbox=True)
    try:
        task.update(identity="1:1:Regression/First", machine="worker", grant_generation=1,
                    endpoint=dict(process=endpoint.id, worker_pid=endpoint.pid, engine=endpoint.engine,
                                  image=None, platform=platform, owner=endpoint.owner, program=endpoint.program,
                                  mailbox=True, offline_seconds=45, linux_toolchain=toolchain,
                                  endpoint_sha256=endpoint.endpoint))
        job = dict(tasks=tasks, group="1", plan=plan["id"], generation="ssh", ticket="test")
        task["dispatch"] = launch(work, "1", allocation(job, task), endpoint, 80)
        assert task["dispatch"] == 0, (work / "units/1/dispatch.log").read_text()
        receipt = collect(store, work, job, "1")
        assert receipt["attempts"][0]["tag"] == "SuccessExec", receipt
        transfer = json.loads((work / "units/1/transfer.json").read_bytes())
        assert transfer["reconnects"] >= 3
        print("PASS detached SSH worker finished through a lost acknowledgement and disconnected collection")
    finally:
        endpoint.close()


async def run(root, container):
    host = asyncssh.generate_private_key("ssh-ed25519")
    client = asyncssh.generate_private_key("ssh-ed25519")
    identity = root / "fixture_key"
    identity.write_bytes(client.export_private_key())
    identity.chmod(0o600)
    public = client.convert_to_public()

    class Server(asyncssh.SSHServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "fixture" and key == public

    spec = ["/usr/bin/python3", "-I", "-B", "-u", "/src/cti/dtm_process.py"]
    base = ["docker", "exec", "-i", container, *spec]
    disconnected = False
    stages = 0

    async def handle(process):
        nonlocal disconnected, stages
        allowed = ("probe", "detach", "status", "exchange", "cancel", "release")
        if process.command not in [" ".join([*spec, action]) for action in allowed]:
            process.exit(1)
            return
        action = process.command.split()[-1]
        data = await process.stdin.read()
        if action == "exchange" and disconnected:
            # No further delivery until the remote endpoint has really finished.
            owner = json.loads(data.splitlines()[0])["owner"]
            assert len(owner) == 32 and owner.isalnum()
            done = await asyncio.create_subprocess_exec(
                "docker", "exec", container, "/usr/bin/test", "-f", "/tmp/opencti-dtm-" + owner + "/finished")
            if await done.wait() != 0:
                process.exit(255)
                return
            disconnected = False
        proc = await asyncio.create_subprocess_exec(*base, action, stdin=asyncio.subprocess.PIPE,
                                                     stdout=asyncio.subprocess.PIPE)
        raw, _ = await proc.communicate(data)
        if action == "exchange" and stages == 0 and proc.returncode == 0:
            stages += 1
            disconnected = True
            process.exit(255)
            return
        process.stdout.write(raw)
        process.exit(proc.returncode)

    ssh = shutil.which("ssh")
    async with asyncssh.listen("127.0.0.1", 0, server_factory=Server, server_host_keys=[host],
                               process_factory=handle, encoding=None) as listener:
        port = listener.get_port()
        known = root / "known"
        known.write_bytes(f"[127.0.0.1]:{port} ".encode() + host.export_public_key())
        config = root / "config"
        config.write_text(f"""Host dtm-loopback
    HostName 127.0.0.1
    Port {port}
    User fixture
    IdentityFile "{identity}"
    IdentitiesOnly yes
    IdentityAgent none
    GlobalKnownHostsFile /dev/null
    UserKnownHostsFile "{known}"
    StrictHostKeyChecking yes
    BatchMode yes
""")
        wrapper = root / "ssh"
        wrapper.write_text(f"""#!{sys.executable} -B
import os, sys
if 'dtm-loopback' not in sys.argv[1:]:
    raise SystemExit(1)
os.execv({ssh!r}, ['ssh', '-F', {str(config)!r}, *sys.argv[1:]])
""")
        wrapper.chmod(0o700)
        os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
        probe = json.loads(subprocess.check_output([*base, "probe"]))
        await asyncio.to_thread(verify, root, probe)
        assert stages == 1 and not disconnected


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Specify a local Linux GCC image ID and enable assertions")
    image = sys.argv[1]
    Engine(image).engine_id()
    with TemporaryDirectory(prefix="dtm-ssh-") as directory:
        command = ["docker", "run", "--rm", "-d", "--init", "--pull=never", "--network", "none",
                   "--read-only", "--tmpfs", "/tmp:exec,nosuid,nodev,size=192m", "--user", "1001:1001",
                   "--cap-drop=ALL", "-v", str(Path(__file__).resolve().parents[2]) + ":/src:ro",
                   "--entrypoint", "/bin/sleep", image, "180"]
        container = subprocess.check_output(command, text=True).strip()
        try:
            asyncio.run(run(Path(directory).resolve(), container))
        finally:
            subprocess.run(["docker", "rm", "--force", container], check=True, stdout=subprocess.DEVNULL)
