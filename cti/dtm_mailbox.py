"""Recover a dropped Docker exec response without running its case twice."""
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
if data:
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
while True:
    item = directory / (seq + "." + str(index) + ".out")
    if item.exists():
        sys.stdout.buffer.write(item.read_bytes())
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
        self.digest = "-"
        self.pending = b""
        self.batch = io.BytesIO()

    def send(self, request):
        check(not self.batch.read(1), "Unconsumed worker evidence")
        self.seq += 1
        self.offset = 0
        self.digest, self.pending = sha256(request), request

    def receive(self, limit):
        for attempt in range(3):
            try:
                header = self.batch.readline(65536)
                while not header:
                    data = self.engine.cli("exec", "-i", self.identifier, "/usr/bin/python3", "-I", "-B",
                                           "-c", EXCHANGE, str(self.seq), str(self.offset), self.digest,
                                           data=self.pending, timeout=12).stdout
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
            except (WorkerError, json.JSONDecodeError, UnicodeDecodeError):
                if attempt == 2:
                    raise
                self.batch = io.BytesIO()
                self.reconnects += 1
                time.sleep(.2 * (attempt + 1))
