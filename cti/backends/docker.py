"""Bounded access to the local Docker CLI for the Phase 2 CPU worker."""

from dataclasses import dataclass
import json
import os
import re
import subprocess
from threading import Thread
import time
import uuid

PLATFORM = "linux/amd64"
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
OWNER_LABEL = "org.opencti.local-job"
STORE_LABEL = "org.opencti.local-store"
LIMITS = {"cpus": 1, "memory_mib": 512, "pids": 128, "timeout_seconds": 30}
LOG_LIMIT = 64 * 1024

PROBE = (
    'test -r /opt/cti/bin/TM.pl && test -x /usr/bin/perl && test -x /bin/bash '
    '&& test -x /usr/local/bin/perl && test -x /opt/open64/bin/opencc '
    '&& test -x /usr/bin/timeout && command -v sha256sum >/dev/null && command -v ksh >/dev/null '
    '&& /usr/bin/perl -e "exit 0" && /opt/open64/bin/opencc --version'
)
NATIVE_PROBE = (
    'test -x /usr/bin/python3 && test -x /bin/bash && test -x /usr/bin/timeout '
    '&& test -x /usr/bin/diff && command -v tar >/dev/null && /opt/open64/bin/opencc --version'
)


class WorkerError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Container:
    id: str
    state: str
    exit_code: int


class DockerWorker:
    def __init__(self, image, *, limits=None):
        if not isinstance(image, str) or not IMAGE_ID.fullmatch(image):
            raise ValueError("Docker worker image must be a full sha256 image ID")
        self.image = image
        self.limits = LIMITS if limits is None else limits

    def options(self, name, owner):
        return [
            "--pull=never", "--platform", PLATFORM,
            "--name", name, "--label", f"{OWNER_LABEL}={owner}",
            "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", f'/tmp:rw,exec,nosuid,nodev,size={self.limits.get("tmpfs_mib", 64)}m', "--shm-size", "16m",
            "--cpus", str(self.limits["cpus"]), "--memory", f'{self.limits["memory_mib"]}m',
            "--pids-limit", str(self.limits["pids"]), "--ulimit", "fsize=8388608:8388608", "--ulimit", "core=0:0",
        ]

    @staticmethod
    def require_local():
        endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
        if not endpoint:
            try:
                endpoint = subprocess.check_output(
                    ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                    text=True, stderr=subprocess.PIPE, timeout=5,
                ).strip()
            except (OSError, subprocess.SubprocessError) as exc:
                raise WorkerError("docker_unavailable", "The local Docker context is unavailable") from exc
        if not endpoint.startswith("unix://"):
            raise WorkerError("docker_not_local", "Select a local Unix-socket Docker context")

    def verify_runtime(self):
        self.require_local()
        try:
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

    def preflight(self, owner, *, native_only=False):
        self.verify_runtime()
        code, raw, state = self.run(
            f"{owner}-{uuid.uuid4().hex}", "probe", ["/bin/sh", "-ec", NATIVE_PROBE if native_only else PROBE], [], timeout=10,
        )
        version = next((line for line in raw.decode("utf-8", errors="replace").splitlines()
                        if line.startswith("Open64 Compiler Suite:")), None)
        if code or state != "exited" or not version:
            message = ("Native worker requires Open64, Python 3, Bash, diff, tar and timeout" if native_only else
                       "Worker cannot run stock Test Manager, Perl and Open64")
            raise WorkerError("worker_prerequisite", message)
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

    @staticmethod
    def mount_args(mounts):
        args = []
        for source, target, read_only in mounts:
            if any(character in str(source) for character in (",", "\r", "\n")):
                raise WorkerError("invalid_mount", "The local work path cannot be passed to Docker")
            args += ["--mount", f"type=bind,src={source},dst={target}" + (",readonly" if read_only else "")]
        return args

    @staticmethod
    def cli(*args, timeout=5, missing=False):
        try:
            result = subprocess.run(["docker", *args], capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorkerError("docker_disconnected", "Docker did not confirm the worker operation") from exc
        if result.returncode:
            if missing and (b"No such object:" in result.stderr or b"No such container:" in result.stderr):
                return None
            raise WorkerError("docker_disconnected", "Docker did not confirm the worker operation")
        return result

    def engine_id(self):
        self.require_local()
        identifier = self.cli("info", "--format", "{{.ID}}").stdout.decode().strip()
        if not identifier or "<no value>" in identifier:
            raise WorkerError("docker_disconnected", "Docker engine identity is unavailable")
        return identifier

    def inspect(self, name, owner, scope, identifier=None):
        result = self.cli("container", "inspect", identifier or name, missing=True)
        if result is None:
            return None
        try:
            data, = json.loads(result.stdout)
            labels = data["Config"]["Labels"] or {}
            found, state = data["Id"], data["State"]
            if (not CONTAINER_ID.fullmatch(found) or (identifier is not None and found != identifier)
                    or data["Name"] != "/" + name or labels.get(OWNER_LABEL) != owner
                    or labels.get(STORE_LABEL) != scope or data["Image"] != self.image):
                raise ValueError("container binding mismatch")
            status = state["Status"]
            if status == "created" and not state["StartedAt"].startswith("0001-01-01"):
                raise ValueError("created state contradicts start history")
            if status not in ("created", "running", "exited", "dead") or type(state["ExitCode"]) is not int:
                raise WorkerError("docker_disconnected", "Docker has not settled the worker state")
            return Container(found, status, state["ExitCode"])
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, WorkerError):
                raise
            raise WorkerError("worker_identity_unverified", "Docker worker ownership could not be verified") from exc

    def create(self, name, owner, scope, command, mounts, timeout):
        self.cli(
            "create", *self.options(name, owner), "--label", f"{STORE_LABEL}={scope}",
            "--init", "--stop-timeout", "1",
            "--log-driver", "local", "--log-opt", "max-size=1m", "--log-opt", "max-file=1",
            "--log-opt", "compress=false",
            *self.mount_args(mounts), "--entrypoint", "/usr/bin/timeout", self.image,
            "--kill-after=2s", f"{timeout}s", *command,
        )

    def start(self, container):
        self.cli("container", "start", container.id)

    def stop(self, container):
        self.cli("container", "stop", "--time", "1", container.id)

    def logs(self, container):
        result = self.cli("container", "logs", container.id)
        return result.stdout[-LOG_LIMIT:], result.stderr[-LOG_LIMIT:]

    def remove(self, container):
        self.cli("container", "rm", container.id, missing=True)

    def run(self, owner, purpose, command, mounts, *, timeout, stop=None):
        name = f"opencti-{purpose}-{owner}"
        args = ["docker", "run", "--rm", *self.options(name, owner), "--log-driver", "none",
                *self.mount_args(mounts), "--entrypoint", command[0], self.image, *command[1:]]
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
            for retry in range(3):
                if self.cancel(name, owner):
                    break
                if retry < 2:
                    time.sleep(0.2 * (retry + 1))
            else:
                state = "cleanup_unconfirmed"
            reader.join()
        return process.returncode, bytes(output), state
