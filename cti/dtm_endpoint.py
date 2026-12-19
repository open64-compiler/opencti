"""Single-unit endpoint executed in the compiler container. Standard library only."""
import hashlib
import json
import io
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time

ROOT = Path("/tmp/opencti")
INPUT = ROOT / "input"
CANCEL = Path("/tmp/dtm-cancel")
CHANNEL = Path("/tmp/dtm-channel") if sys.argv[2:] == ["mailbox"] else None
sequence = offset = 0
batch = None
RELEASE = None
CHANNEL_LIMIT = None


def emit(kind, data=b"", **fields):
    header = dict(kind=kind, size=len(data), digest=hashlib.sha256(data).hexdigest(), **fields)
    global offset
    frame = json.dumps(header).encode() + b"\n" + data
    if CHANNEL:
        global CHANNEL_LIMIT
        if CHANNEL_LIMIT is not None:
            CHANNEL_LIMIT -= len(frame)
            if CHANNEL_LIMIT < 0:
                raise ValueError("Detached response budget exceeded")
        temp = CHANNEL / "sending"
        temp.write_bytes(frame)
        temp.replace(CHANNEL / f"{sequence}.{offset}.out")
        offset += 1
    else:
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()


def receive():
    global sequence, offset, batch
    stream = sys.stdin.buffer
    if batch is not None:
        stream = batch
    elif CHANNEL:
        # A subsequent request acknowledges all frames of the previous one.
        signal.alarm(300)
        request = CHANNEL / f"{sequence+1}.in"
        while not request.exists():
            if RELEASE and RELEASE.exists():
                raise InterruptedError("Released before staging")
            time.sleep(.025)
        signal.alarm(0)
        for old in CHANNEL.glob(f"{sequence}.*"):
            old.unlink()
        sequence, offset = sequence + 1, 0
        stream = io.BytesIO(request.read_bytes())
    header = json.loads(stream.readline(65536))
    size = header["size"]
    if not 0 <= size <= 8 * 1024 * 1024:
        raise ValueError("Invalid transfer size")
    data = stream.read(size)
    if len(data) != size or hashlib.sha256(data).hexdigest() != header["digest"]:
        raise ValueError("Corrupt input")
    if header.get("offline_seconds"):
        if not CHANNEL or sequence != 1 or batch is not None or header["kind"] != "unit" or not 1 <= header["offline_seconds"] <= 3600:
            raise ValueError("Invalid offline unit")
        batch = stream
    return header, data


def serve(phase=None, host=None, **identity):
    # The controller supplies its installed phase implementation as a fixed
    # interpreter argument. No job-supplied Python module is imported.
    if phase is None:
        import importlib.util
        path = Path("/tmp/phase_worker.py")
        path.write_text(sys.argv[1])
        spec = importlib.util.spec_from_file_location("phase_worker", path)
        phase = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(phase)
    phase.IN, phase.OUT = ROOT / "recipe", ROOT / "return"
    phase.INPUT, phase.WORK = INPUT, ROOT / "output/work"
    host = host or socket.gethostname()
    if platform.machine() not in {"aarch64", "x86_64", "riscv64"} or not all(shutil.which(tool) for tool in ("tar", "cmp", "diff", "bash")):
        raise ValueError("Missing native worker prerequisites")
    if CHANNEL:
        CHANNEL.mkdir(mode=0o700)
    emit("ready", host=host, pid=os.getpid(), arch=platform.machine(), **identity)
    init, packet = receive()
    if init["kind"] != "unit" or init["host"] != host:
        raise ValueError("Wrong worker")
    unit = init["identity"].split(":", 2)[2]
    binding = init["binding"]
    emit("accepted", binding=binding, packet=init["digest"], host=host, identity=init["identity"])
    # Re-materialize the pinned input for every case. No mutable case
    # workspace is reused by the next case or by a subsequent assignment.
    original = phase.publish_progress
    execute = phase.run_command

    def native_command(step, stage, work, *args, **kwargs):
        # Catch wrappers and late compiler options even on hosts with binfmt emulation.
        if stage in ("run", "pgo-train") and step[0].startswith("./"):
            with (work / step[0]).open("rb") as stream:
                header = stream.read(20)
            if message.get("driver") == "script" and header.startswith(b"#!"):
                return execute(step, stage, work, *args, **kwargs)
            machine = {"x86_64": 62, "aarch64": 183, "riscv64": 243}[platform.machine()]
            if header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != machine:
                raise ValueError("Refusing to execute a foreign binary")
        return execute(step, stage, work, *args, **kwargs)

    phase.run_command = native_command

    def progress(digest, events, name, state):
        original(digest, events, name, state)
        emit("progress", (phase.OUT / "progress.json").read_bytes(),
             binding=binding, case=case, at=time.time_ns())

    phase.publish_progress = progress
    while True:
        message, data = receive()
        if message["binding"] != binding:
            raise ValueError("Wrong allocation")
        if message["kind"] == "end":
            emit("finished", binding=binding)
            if CHANNEL:
                retention = 60 + init.get("offline_seconds", 0)
                if RELEASE:
                    (RELEASE.parent / "finished").touch()
                    until = time.monotonic() + retention
                    while not RELEASE.exists() and time.monotonic() < until:
                        time.sleep(.1)
                else:
                    time.sleep(retention)
            return
        recipe = json.loads(data)
        case = message["case"]
        nested = message.get("driver") == "script" and recipe["unit"].startswith(unit + "/")
        if message["kind"] != "case" or (recipe["unit"] != unit and not nested):
            raise ValueError("Wrong unit")
        signal.alarm(message["timeout"])
        if ROOT.exists():
            shutil.rmtree(ROOT)
        INPUT.mkdir(parents=True)
        phase.IN.mkdir()
        phase.OUT.mkdir()
        (phase.IN / "recipe.json").write_bytes(data)
        subprocess.run(["/usr/bin/tar", "--no-same-owner", "-xf", "-", "-C", INPUT],
                       input=packet, stdout=subprocess.DEVNULL, check=True)
        started = time.time_ns()
        phase.main(cancellation=CANCEL.exists, live_progress=True)
        ended = time.time_ns()
        for item in sorted(phase.OUT.iterdir()):
            if item.name in {"trace.json", "result.json", "evidence.tar"} or item.suffix in {".stdout", ".stderr"}:
                if item.is_symlink() or not item.is_file() or item.stat().st_nlink != 1:
                    raise ValueError("Invalid return file")
                with item.open("rb") as stream:
                    if item.suffix in {".stdout", ".stderr"}:
                        stream.seek(max(0, item.stat().st_size - phase.STREAM_LIMIT))
                    emit("file", stream.read(), binding=binding, case=case, name=item.name)
        emit("returned", binding=binding, case=case, recipe=message["digest"],
             started_ns=started, ended_ns=ended, host=host)
        signal.alarm(0)


if __name__ == "__main__":
    serve()
