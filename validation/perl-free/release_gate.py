"""Verify the native release assets and exercise them in a Perl-free ARM64 controller."""

import argparse
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.backends.docker import DockerWorker
from cti.snapshots import archive_entries
from cti.store import sha256

BUILDER = runpy.run_path(str(ROOT / "validation/perl-free/build_release.py"))
SMOKE = runpy.run_path(str(ROOT / "validation/native-release-cutover/check.py"))
ASSET = "opencti-native.tar.gz"
SETUP = "setup-opencti"
DOCKER_CLI = "docker@sha256:625d9431a9f54c5a2bc90f24f0e1c3d55b1349fd857dd85035f98c2c9acbdd4d"
INPUTS = "opencti/cti_regression/lno-inputs.tar"
RV64_WRAPPER = "tools/open64-rvcc"
RV64_TOOLS = {RV64_WRAPPER: 0o755, "tools/open64-rvcc.Dockerfile": 0o644}
PERL_FREE = r"""
if command -v perl; then exit 1; fi
perl_file=$(find / -xdev \( -type f -o -type l \) \( -iname '*.pl' -o -iname '*.pm' \
 -o -name perl -o -name 'perl5.*' -o -name 'libperl.so*' \) -print -quit)
if [ -n "$perl_file" ]; then printf 'Perl file found: %s\n' "$perl_file" >&2; exit 1; fi
test ! -e /opt/cti/bin/TM.pl
"""


def verify_rv64_file(name, mode, data):
    if mode != RV64_TOOLS[name] or data != (ROOT / name).read_bytes():
        raise ValueError(f"Wrong permissions or contents for RV64 tool: {name}")


def verify_installed_rv64(checkout):
    digests = {}
    for name in RV64_TOOLS:
        path = checkout / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing regular RV64 tool: {name}")
        data = path.read_bytes()
        verify_rv64_file(name, stat.S_IMODE(path.stat().st_mode), data)
        digests[name] = sha256(data)
    # This path does not require a compiler, a target machine or a sysroot.
    target = subprocess.check_output([checkout / RV64_WRAPPER, "-dumpmachine"], text=True, timeout=10).strip()
    if target != "riscv64-unknown-linux-gnu":
        raise ValueError("Incorrect target reported by the installed RV64 wrapper")
    return {"dumpmachine": target, "sha256": digests}


def verify_assets(assets):
    archive = assets / ASSET
    bootstrap = assets / SETUP
    digest = sha256(archive.read_bytes())
    if (assets / (ASSET + ".sha256")).read_text(encoding="ascii").split() != [digest, ASSET]:
        raise ValueError("The staged release archive does not match its SHA-256 sidecar")
    packets = 0
    missing = set(RV64_TOOLS)
    with tarfile.open(archive, mode="r:gz") as contents:
        for member in contents:
            if not member.isfile():
                raise ValueError(f"Expected a regular release file: {member.name}")
            with contents.extractfile(member) as stream:
                raw = stream.read()
            BUILDER["verify_perl_free_entry"](member.name, raw)
            name = member.name.removeprefix("opencti/")
            if member.name.startswith("opencti/") and name in RV64_TOOLS:
                if name not in missing:
                    raise ValueError(f"Duplicate RV64 tool: {name}")
                verify_rv64_file(name, member.mode, raw)
                missing.remove(name)
            if member.name.endswith(".tar"):
                BUILDER["verify_campaign_packet"](member.name, raw)
                packets += 1
        if missing:
            raise ValueError("Missing RV64 tools: " + ", ".join(sorted(missing)))
        assert packets and contents.extractfile("opencti/tools/setup-opencti").read() == bootstrap.read_bytes()
        assert bootstrap.read_bytes() == (ROOT / "tools/setup-opencti").read_bytes()
        inputs = archive_entries(contents.extractfile(INPUTS).read())
    return digest, packets, inputs


def verify_default_download(assets, root, digest):
    installer = runpy.run_path(str(assets / SETUP))
    tag = installer["RELEASE_TAG"]
    prefix = f"/open64-compiler/opencti/releases/download/{tag}/"
    requests = []

    class Assets(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            name = self.path.removeprefix(prefix)
            if self.path != prefix + name or name not in (ASSET, ASSET + ".sha256"):
                self.send_error(404)
                return
            requests.append(self.path)
            raw = (assets / name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Assets) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def mirror(url, **kwargs):
                scheme, hostname, path, query, fragment = urlsplit(url)
                assert (scheme, hostname, query, fragment) == ("https", "github.com", "", "")
                return urlopen(f"http://127.0.0.1:{server.server_port}{path}", **kwargs)

            args = [str(assets / SETUP), "--install-dir", str(root), "--port", "0"]
            with patch.object(sys, "argv", args), patch.dict(installer["download"].__globals__, urlopen=mirror):
                with redirect_stdout(StringIO()):
                    installer["main"]()
        finally:
            server.shutdown()
            thread.join()
    assert requests == [prefix + ASSET + ".sha256", prefix + ASSET]
    assert (root / "releases" / tag / ".opencti-release-sha256").read_text().strip() == digest
    assert (root / "start-dashboard").is_file()
    return tag


def verify_install(assets, worker, work):
    subprocess.run(["/bin/sh", "-ec", PERL_FREE], check=True)
    subprocess.run(["docker", "run", "--rm", "--pull=never", "--platform", "linux/arm64", "--network", "none",
                    "--read-only", "--entrypoint", "/bin/sh", worker, "-ec", PERL_FREE], check=True)
    digest, packets, inputs = verify_assets(assets)
    default = work / "default-install"
    tag = verify_default_download(assets, default, digest)
    rv64 = verify_installed_rv64(default / "releases" / tag)
    stored = work / "state"
    offline = work / "offline"
    offline.mkdir()
    workflow = SMOKE["packaged"](offline, inputs, assets / ASSET, worker, state=stored)
    assert workflow["archive_sha256"] == digest
    print(json.dumps({
        "installer_pin": tag,
        "archive_sha256": digest,
        "perl_free_campaign_packets": packets,
        "controller_and_worker_without_perl": True,
        "release_download_checked_against_staged_assets": True,
        "installed_rv64_tools": rv64,
        "worker_image": worker,
        "b02": "separate_verification_computer",
        "local_workflow": workflow,
    }, indent=2, sort_keys=True))


def verify_sources():
    """Check the tracked tree on the CI host before entering the Git-free controller."""
    for script in ("test_boundary.py", "source_gate.py"):
        subprocess.run([sys.executable, "-B", ROOT / "validation/perl-retirement" / script],
                       cwd=ROOT, stdout=sys.stderr, check=True)


def run_controller(assets, worker, cli_image):
    DockerWorker.require_local()
    verify_assets(assets)
    image, platform = SMOKE["inspect"](worker)
    assert platform == "linux/arm64", "Select a local Linux ARM64 GCC worker"
    cli_id, platform = SMOKE["inspect"](cli_image)
    assert platform == "linux/arm64", "Select a local Linux ARM64 Docker CLI image"
    with TemporaryDirectory(prefix="opencti-release-gate-") as folder:
        work = Path(folder).resolve()
        docker_cli = work / "docker"
        container = subprocess.check_output(["docker", "create", "--pull=never", cli_id], text=True).strip()
        try:
            subprocess.run(["docker", "cp", f"{container}:/usr/local/bin/docker", docker_cli], check=True)
        finally:
            subprocess.run(["docker", "rm", container], check=True, stdout=subprocess.DEVNULL)
        docker_cli.chmod(0o555)
        # The Docker engine must be able to see the same scratch paths as its client.
        args = ["docker", "run", "--rm", "--pull=never", "--platform", "linux/arm64", "--network", "none", "--read-only",
                "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges",
                "--mount", f"type=bind,source={ROOT},target=/src,readonly",
                "--mount", f"type=bind,source={assets},target=/release-assets,readonly",
                "--mount", f"type=bind,source={work},target={work}",
                "--mount", f"type=bind,source={docker_cli},target=/usr/local/bin/docker,readonly",
                "--mount", "type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock",
                "--env", "DOCKER_HOST=unix:///var/run/docker.sock", "--env", f"TMPDIR={work}",
                "--entrypoint", "/usr/bin/python3", image, "-B", "/src/validation/perl-free/release_gate.py",
                "--assets", "/release-assets", "--worker", image, "--controller-work", str(work)]
        subprocess.run(args, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True, help="directory with the archive, SHA-256 sidecar and installer")
    parser.add_argument("--worker", required=True, help="cached Perl-free Linux ARM64 GCC worker image")
    parser.add_argument("--cli-image", default=DOCKER_CLI, help="cached Linux ARM64 image containing the Docker CLI")
    parser.add_argument("--controller-work", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.controller_work is not None:
        with TemporaryDirectory(prefix="acceptance-", dir=args.controller_work) as folder:
            os.environ["TMPDIR"] = folder
            verify_install(args.assets, args.worker, Path(folder))
    else:
        verify_sources()
        run_controller(args.assets.resolve(), args.worker, args.cli_image)


if __name__ == "__main__":
    main()
