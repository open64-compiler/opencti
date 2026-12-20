"""Exercise actual signed Classic operations inside the network-disabled scheduler fixture."""
import os
import pwd
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from java import ROOT, stage


def test(home):
    config, _ = stage(home)
    username = pwd.getpwuid(os.getuid()).pw_name
    config.write_text(config.read_text().replace("<admin>fixture", "<admin>" + username))
    (home / "dtm/log").mkdir()
    key = home / "admin.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    os.environ["DTM_ADMIN_KEY_FILE"] = str(key)
    subprocess.run(["javac", "-d", home, *sorted((ROOT / "dtm/src").glob("*.java")),
                    Path(__file__).with_name("AdminFixture.java")], check=True)
    authority = home / "authority.txt"
    os.environ["DTM_HOST_AUTHORITY_FILE"] = str(authority)
    command = ["java", "-cp", home, "AdminFixture", config]
    for data, reason in [("classic worker-a\nmanaged worker-b", "not assigned to Classic"),
                         ("shared worker-a worker-b", "private host claims directory"),
                         ("classic worker-a worker-b\nmanaged WORKER-B.", "Duplicate host")]:
        authority.write_text(data)
        rejected = subprocess.run(command, cwd=home, capture_output=True, timeout=8, text=True)
        assert rejected.returncode and reason in rejected.stderr, rejected
    authority.write_text("classic worker-a\nclassic worker-b\nmanaged gpu-a gpu-a.example\n")
    server = subprocess.Popen(command,
                              cwd=home, stdout=subprocess.PIPE, text=True)

    def cli(*args, fail=False):
        result = subprocess.run([sys.executable, "-B", ROOT / "dtm/bin/dtm.py", "classic",
                                 "--config", config, *args], text=True, capture_output=True, timeout=10)
        assert result.returncode == int(fail), (args, result)
        return result.stdout

    try:
        assert "READY\n" in iter(server.stdout.readline, "")
        for op in ["CREATEPOOL%" + username + "%Bad", "ENABLE%worker-a%" + username,
                   "DELETEPOOL%" + username + "%Default", "SETLAUNCH%" + username + "%1:1"]:
            with socket.create_connection(("127.0.0.1", 6969), timeout=3) as client:
                client.sendall((op + "\n").encode())
                assert client.recv(1024).startswith(b"FAIL%")
        wrong = home / "wrong.key"
        wrong.write_bytes(os.urandom(32))
        wrong.chmod(0o600)
        os.environ["DTM_ADMIN_KEY_FILE"] = str(wrong)
        cli("-createpool", "Build", fail=True)
        os.environ["DTM_ADMIN_KEY_FILE"] = str(key)
        cli("-createpool", "Build")
        for host in ("gpu-a", "gpu-a.example", "unlisted"):
            cli("-addmachine", host, "-sameas", "worker-a", "-pool", "Build", fail=True)
        assert "gpu-a" not in cli("-pool_status", "Build")
        print("Classic host ownership checked at startup and signed registration")
        cli("-addmachine", "worker-a,worker-b", "-frompool", "Default", "-pool", "Build")
        cli("-addmachine", "worker-a", "-frompool", "Default", "-pool", "Build", fail=True)
        assert cli("-pool_status", "Build").count("worker-a") == 1
        cli("-enable", "worker-a")
        cli("-detachmachine", "worker-a", "-pool", "Build", fail=True)
        cli("-disable", "worker-a", "-info", "maintenance")
        cli("-rmmachine", "worker-a", "-pool", "Build", fail=True)
        cli("-detachmachine", "worker-a", "-pool", "Build")
        assert "worker-a" in cli("-dynamic") and "worker-a" not in cli("-pool_status", "Build")
        cli("-deletepool", "Build", fail=True)
        assert "PASS" in cli("-rmmachine", "missing,worker-b", fail=True)
        assert "worker-b" not in cli("-pool_status", "Default,Build")
        cli("-deletepool", "Build")
        cli("-rmmachine", "worker-a")
        cli("-deletepool", "Default", fail=True)
        print("Classic pool administration passed")
    finally:
        server.terminate()
        server.wait(timeout=5)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        test(Path(directory))
