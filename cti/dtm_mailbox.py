"""Recover an interrupted worker exchange without running its case twice."""
import io
import json
import time

from .backends.docker import WorkerError
from .dtm_pools import check
from .store import sha256

# Installed controller code only. The allocation has its own private tmpfs.
# Link a complete request atomically. Repeating that request is read-only.
EXCHANGE = r"""
import hashlib, os, pathlib, sys, tempfile, time
seq, offset, digest = sys.argv[1:]
directory = pathlib.Path("/tmp/dtm-channel")
target = directory / (seq + ".in")
data = sys.stdin.buffer.read()
if data and not target.exists():
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("incomplete command")
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            pass
if digest != "-" and hashlib.sha256(target.read_bytes()).hexdigest() != digest:
    raise ValueError("conflicting command")
until = time.monotonic() + 1
index = int(offset)
sent = 0
while sent < 8 * 1024 * 1024:
    item = directory / (seq + "." + str(index) + ".out")
    if item.exists():
        sent += sys.stdout.buffer.write(item.read_bytes())
        index += 1
    elif index > int(offset) or time.monotonic() >= until:
        break
    else:
        time.sleep(.025)
"""


class Mailbox:
    def __init__(self, engine, identifier):
        self.engine, self.identifier = engine, identifier
        self.seq = self.offset = self.reconnects = 0
        self.offline_seconds = 0
        self.cancelled = None
        self.expected_engine = None
        self.digest = "-"
        self.pending = b""
        self.collect_only = False
        self.batch = io.BytesIO()

    def send(self, request):
        check(not self.batch.read(1), "Unconsumed worker evidence")
        self.seq += 1
        self.offset = 0
        self.digest, self.pending = sha256(request), b"" if self.collect_only else request

    def validate(self, bound):
        check(self.identifier == bound["container"] and self.engine.engine_id() == bound["engine"]
              and self.engine.image == bound.get("worker_image", bound["image"]),
              "Wrong Docker engine or worker image")

    def exchange(self, reconnect):
        if reconnect:
            check(self.engine.engine_id() == self.expected_engine, "Docker engine changed during reconnect")
        if self.cancelled and self.cancelled():
            self.engine.cli("exec", self.identifier, "/usr/bin/touch", "/tmp/dtm-cancel")
            self.cancelled = None
        return self.engine.cli("exec", "-i", self.identifier, "/usr/bin/python3", "-I", "-B",
                               "-c", EXCHANGE, str(self.seq), str(self.offset), self.digest,
                               data=self.pending, timeout=12).stdout

    def receive(self, limit):
        deadline = None
        attempt = 0
        while True:
            try:
                header = self.batch.readline(65536)
                while not header:
                    data = self.exchange(bool(self.offline_seconds and attempt))
                    self.pending = b""
                    self.batch = io.BytesIO(data)
                    header = self.batch.readline(65536)
                    if not header and self.seq == 0:
                        raise WorkerError("startup", "Worker did not announce readiness")
                fields = json.loads(header)
                size = fields["size"]
                check(type(size) is int and 0 <= size <= limit, "Invalid mailbox length")
                body = self.batch.read(size)
                if len(body) != size or sha256(body) != fields["digest"]:
                    raise WorkerError("transfer", "Incomplete response")
                self.offset += 1
                return fields, body
            except (WorkerError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                if self.offline_seconds and getattr(exc, "code", None) in ("docker_disconnected", "linux_disconnected"):
                    deadline = deadline or time.monotonic() + self.offline_seconds
                    if time.monotonic() >= deadline:
                        raise
                elif attempt >= 2:
                    raise
                self.batch = io.BytesIO()
                self.reconnects += 1
                attempt += 1
                time.sleep(min(2, .2 * attempt))
