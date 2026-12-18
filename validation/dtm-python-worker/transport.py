"""Exercise the Docker SSH command path through a local stdio adapter, without a network."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def interrupt_first_archive(root):
    """Drop one real Docker reply after execution, before the controller sees it."""
    binary = shutil.which("docker")
    proxy = root / "docker"
    proxy.write_text(f"""#!{sys.executable} -B
import os, sys, subprocess
binary = {binary!r}
args = sys.argv[1:]
if "exec" in args and "dtm-channel" in " ".join(args):
    result = subprocess.run([binary, *args], stdout=subprocess.PIPE)
    if b'"evidence.tar"' in result.stdout and result.returncode == 0:
        try:
            with open({str(root / "interrupted")!r}, "x") as marker:
                marker.write(args[2])
            sys.stdout.buffer.write(result.stdout[:200])
            sys.exit(1)
        except FileExistsError:
            pass
    sys.stdout.buffer.write(result.stdout)
    sys.exit(result.returncode)
os.execv(binary, [binary, *args])
""")
    proxy.chmod(0o700)
    os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]


def check(image, root):
    from cti.dtm_containers import Endpoint
    from cti.dtm_hosts import Engine
    from cti.dtm_mailbox import Mailbox
    from cti.store import canonical, sha256
    from uuid import uuid4
    engine_id = Engine(image).engine_id()
    # The real Docker CLI negotiates the Engine API over this private pipe.
    # This fixture never invokes OpenSSH, opens a listener or resolves a host.
    ssh = root / "ssh"
    ssh.write_text(f"""#!{sys.executable} -B
import os, sys
with open({str(root / 'argv')!r}, "w") as log:
    log.write(repr(sys.argv[1:]))
if sys.argv[1:] not in (["--", "dtm-fixture", "docker", "system", "dial-stdio"],
                         ["-o ConnectTimeout=30", "-T", "--", "dtm-fixture", "docker system dial-stdio"]):
    raise SystemExit("Unexpected arguments " + repr(sys.argv[1:]))
with open({str(root / 'dialed')!r}, "a") as log:
    log.write("dial\\n")
os.execvp("docker", ["docker", "system", "dial-stdio"])
""")
    ssh.chmod(0o700)
    os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
    site = Engine(image, {"ssh": "dtm-fixture", "engine": engine_id})
    try:
        assert site.sample()["engine"] == engine_id
        assert (root / "dialed").exists()
        worker = Endpoint(site, "fixture", uuid4().hex)
        try:
            box = Mailbox(site, worker.id)
            for kind, reply in [("unit", "accepted"), ("end", "finished")]:
                message = dict(kind=kind, digest=sha256(b""), size=0, host="fixture",
                               identity="1:1:Regression/fixture", binding="x")
                box.send(canonical(message) + b"\n")
                assert box.receive(4096)[0]["kind"] == reply
        finally:
            worker.close()
        try:
            Engine(image, {"ssh": "dtm-fixture", "engine": "0"*32}).engine_id()
        except ValueError as exc:
            assert "Unexpected Docker engine" in str(exc)
        else:
            raise AssertionError("engine substitution")
    except Exception:
        print(site.prefix, (root / "argv").read_text() if (root / "argv").exists() else "no invocation", file=sys.stderr)
        raise
    print("Docker SSH CLI over local stdio passed engine pinning, probe, staging and cleanup")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        check(sys.argv[1], Path(directory))
