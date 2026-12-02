"""Validate the local worker's sealed result transfer before installing it."""

import errno
import tarfile

from .backends.docker import WorkerError
from .ingest import archive_files
from .snapshots import read_regular
from .store import sha256
from .test_manager import completed_archive


def verified_return(root, unit, filename, master):
    output = root / "output"
    try:
        seal = read_regular(output / "results.sha256", 65)
        raw = read_regular(output / "results.tar")
    except FileNotFoundError as exc:
        raise WorkerError("result_unavailable", "The worker result or its checksum is missing") from exc
    except ValueError as exc:
        raise WorkerError("transfer_invalid", "The worker result exceeds its transfer limits") from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise WorkerError("transfer_invalid", "The worker result uses an unsafe link") from exc
        raise
    if seal != (sha256(raw) + "\n").encode() or len(raw) % 512 or not raw.endswith(bytes(1024)):
        raise WorkerError("transfer_invalid", "The worker result archive is truncated or its checksum differs")

    try:
        returned = archive_files(raw)
        tag, files, log = completed_archive(returned, unit, filename)
    except (ValueError, tarfile.TarError) as exc:
        raise WorkerError("result_unavailable", "The result archive lacks a valid Test Manager summary or result") from exc
    required = {"compile.sh"}
    if tag in ("SuccessExec", "DiffPgmOut"):
        required.update(("run.sh", "actual.out"))
        if returned.get("used-master.out") != master:
            raise WorkerError("baseline_unverified", "Test Manager did not use the approved captured master")
    if not required.issubset(files):
        raise WorkerError("result_unavailable", "The result archive is missing required compiler or runtime artifacts")
    files["summary.log"] = log
    return tag, files, raw


def diagnostic_files(root):
    files = {}
    problem = None
    for name in ("launcher.stdout", "launcher.stderr", "partial.stdout", "partial.stderr", "partial.compiler.stderr"):
        path = root / "output" / name if name.startswith("partial.") else root / name
        try:
            files[name] = read_regular(path, 64 * 1024)
        except FileNotFoundError:
            continue
        except ValueError:
            problem = {"code": "transfer_invalid", "message": "A diagnostic stream is outside its transfer limits"}
        except OSError as exc:
            if exc.errno != errno.ELOOP:
                raise
            problem = {"code": "transfer_invalid", "message": "A diagnostic stream uses an unsafe link"}
    return files, problem
