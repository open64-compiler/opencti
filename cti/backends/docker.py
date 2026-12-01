"""Bounded access to the local Docker CLI for the Phase 2 CPU worker."""

import json
import os
import re
import subprocess
from threading import Thread
import time

PLATFORM = "linux/amd64"
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
OWNER_LABEL = "org.opencti.local-job"
LIMITS = {"cpus": 1, "memory_mib": 512, "pids": 128, "timeout_seconds": 30}
LOG_LIMIT = 64 * 1024

PROBE = (
    'test -r /opt/cti/bin/TM.pl && test -x /usr/bin/perl && test -x /bin/bash '
    '&& test -x /usr/local/bin/perl && test -x /opt/open64/bin/opencc '
    '&& command -v ksh >/dev/null && /usr/bin/perl -e "exit 0" && /opt/open64/bin/opencc --version'
)


class WorkerError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class DockerWorker:
    def __init__(self, image):
        if not isinstance(image, str) or not IMAGE_ID.fullmatch(image):
            raise ValueError("Docker worker image must be a full sha256 image ID")
        self.image = image

    def options(self, name, owner):
        return [
            "docker", "run", "--rm", "--pull=never", "--platform", PLATFORM,
            "--name", name, "--label", f"{OWNER_LABEL}={owner}",
            "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=64m", "--shm-size", "16m",
            "--cpus", str(LIMITS["cpus"]), "--memory", f'{LIMITS["memory_mib"]}m',
            "--pids-limit", str(LIMITS["pids"]), "--ulimit", "fsize=8388608:8388608", "--log-driver", "none",
        ]

    def preflight(self, owner):
        endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
        try:
            if not endpoint:
                endpoint = subprocess.check_output(
                    ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                    text=True, stderr=subprocess.PIPE, timeout=5,
                ).strip()
            if not endpoint.startswith("unix://"):
                raise WorkerError("docker_not_local", "Select a local Unix-socket Docker context")
            engine = subprocess.check_output(
                ["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"],
                text=True, stderr=subprocess.PIPE, timeout=5,
            ).strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorkerError("docker_unavailable", "The local Docker engine is unavailable") from exc
        if engine != PLATFORM:
            raise WorkerError("unsupported_engine", "The control requires a native linux/amd64 Docker engine")
        try:
            metadata = subprocess.check_output(
                ["docker", "image", "inspect", self.image], stderr=subprocess.PIPE, timeout=5,
            )
            image, = json.loads(metadata)
        except subprocess.CalledProcessError as exc:
            raise WorkerError("image_unavailable", "The pinned worker image is unavailable locally") from exc
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise WorkerError("image_unavailable", "Cannot verify the pinned local worker image") from exc
        if not isinstance(image, dict) or (image.get("Id"), image.get("Os"), image.get("Architecture")) != (
            self.image, "linux", "amd64",
        ):
            raise WorkerError("incompatible_image", "The pinned worker must be a linux/amd64 image")
        if (image.get("Config") or {}).get("Volumes"):
            raise WorkerError("incompatible_image", "Worker declares an unapproved image volume")
        code, raw, state = self.run(
            owner, "probe", ["/bin/sh", "-ec", PROBE], [], timeout=10,
        )
        version = next((line for line in raw.decode("utf-8", errors="replace").splitlines()
                        if line.startswith("Open64 Compiler Suite:")), None)
        if code or state != "exited" or not version:
            raise WorkerError("worker_prerequisite", "Worker cannot run stock Test Manager, Perl and Open64")
        return version

    @staticmethod
    def cancel(name, owner):
        """Remove an owned container by its inspected ID; an absent container is already stopped."""
        try:
            inspect = subprocess.run(
                ["docker", "container", "inspect", name],
                capture_output=True, text=True, timeout=5,
            )
            if inspect.returncode:
                return "No such" in inspect.stderr
            container, = json.loads(inspect.stdout)
            identifier = container["Id"]
            if (not CONTAINER_ID.fullmatch(identifier)
                    or (container["Config"]["Labels"] or {}).get(OWNER_LABEL) != owner):
                return False
            removed = subprocess.run(
                ["docker", "container", "rm", "--force", identifier],
                capture_output=True, text=True, timeout=5,
            )
            return removed.returncode == 0 or "No such" in removed.stderr
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return False

    def run(self, owner, purpose, command, mounts, *, timeout, stop=None):
        name = f"opencti-{purpose}-{owner}"
        args = self.options(name, owner)
        for source, target, read_only in mounts:
            if any(character in str(source) for character in (",", "\r", "\n")):
                raise WorkerError("invalid_mount", "The local work path cannot be passed to Docker")
            args += ["--mount", f"type=bind,src={source},dst={target}" + (",readonly" if read_only else "")]
        args += ["--entrypoint", command[0], self.image, *command[1:]]
        output = bytearray()
        try:
            process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise WorkerError("docker_unavailable", "Could not launch the local Docker client") from exc

        def drain():
            with process.stdout:
                while True:
                    block = process.stdout.read1(8192)
                    if not block:
                        break
                    output.extend(block[:max(0, LOG_LIMIT - len(output))])

        reader = Thread(target=drain, daemon=True)
        reader.start()
        state = "exited"
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if stop is not None and stop.is_set():
                    state = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    state = "timed_out"
                    break
                time.sleep(0.05)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            if not self.cancel(name, owner):
                state = "cleanup_unconfirmed"
            reader.join()
        return process.returncode, bytes(output), state
