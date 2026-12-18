"""Real OpenSSH to an ephemeral, key-only loopback fixture. No site SSH configuration."""
import asyncio
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import asyncssh

from managed import check
from cti.dtm_hosts import Engine


async def run(root, scheduler, image):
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

    async def handle(process):
        if process.command != "docker system dial-stdio":
            process.exit(1)
            return
        docker = await asyncio.create_subprocess_exec(
            "docker", "system", "dial-stdio", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

        async def copy(source, dest):
            while data := await source.read(65536):
                dest.write(data)
                await dest.drain()
            dest.write_eof()

        tasks = [asyncio.create_task(copy(process.stdin, docker.stdin)),
                 asyncio.create_task(copy(docker.stdout, process.stdout))]
        try:
            # Docker half-closes the request stream before reading replies.
            await tasks[1]
        except (BrokenPipeError, ConnectionError, asyncssh.Error):
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if docker.returncode is None:
                docker.terminate()
            await docker.wait()
            process.exit(0)

    ssh = shutil.which("ssh")
    engine = Engine(image).engine_id()  # Reject nonlocal Docker contexts first.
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
        os.environ["DTM_TEST_RESUMABLE"] = "1"
        site = {"ssh": "dtm-loopback", "engine": engine}
        sample = await asyncio.to_thread(Engine(image, site).sample)
        assert sample["engine"] == engine
        print("Pinned Docker engine verified over loopback SSH", flush=True)
        work = root / "acceptance"
        work.mkdir()
        await asyncio.to_thread(check, work, scheduler, image, loopback=site)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="dtm-ssh-") as directory:
        asyncio.run(run(Path(directory).resolve(), *sys.argv[1:]))
