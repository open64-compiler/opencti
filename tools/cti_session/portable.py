"""Read and write bounded, self-contained portable session bundles."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo

from cti.worker_profiles import MAX_CAPTURE_MIB

from .capture import SessionError, normalize

MIB = 1024 * 1024
BUNDLE_LIMIT = 16 * MIB
# Include the original input archive, restored source, duplicated dependencies and ZIP metadata.
REPLAY_OVERHEAD = 32 * MIB
METADATA_LIMIT = 128 * 1024


def document(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def bundle_limit(spec):
    if "resources" not in spec:
        return BUNDLE_LIMIT
    return max(BUNDLE_LIMIT, spec["resources"].get("capture_mib", 8) * MIB + REPLAY_OVERHEAD)


def bundle_bytes(schema, metadata, members):
    limit = BUNDLE_LIMIT
    if schema == "opencti.session-bundle/v1" and "session.json" in members:
        if len(members["session.json"]) > METADATA_LIMIT:
            raise SessionError("Session metadata exceeds its size limit")
        spec = json.loads(members["session.json"])
        if "resources" in spec:
            limit = bundle_limit(normalize(spec))
    files = {name: sha256(data).hexdigest() for name, data in members.items()}
    manifest = document({"schema": schema, **metadata, "files": files})
    if sum(map(len, members.values())) + len(manifest) > limit:
        raise SessionError("Session bundle exceeds its size limit")
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(ZipInfo("manifest.json"), manifest)
        for name, content in sorted(members.items()):
            archive.writestr(ZipInfo(name), content)
    return output.getvalue()


def copy_verified(archive, info, destination, expected):
    checksum = sha256()
    remaining = info.file_size
    with archive.open(info) as source, destination.open("xb") as output:
        for data in iter(lambda: source.read(min(MIB, remaining + 1)), b""):
            if len(data) > remaining:
                raise SessionError("Session bundle member exceeds its declared size")
            remaining -= len(data)
            checksum.update(data)
            output.write(data)
    if remaining or checksum.hexdigest() != expected:
        raise SessionError("Session bundle member digest mismatch")


@contextmanager
def unpack_bundle(source):
    """Verify every member while extracting fixed filenames into a private directory."""
    with TemporaryDirectory(prefix="opencti-capsule-") as directory:
        target = Path(directory)
        try:
            size = len(source) if isinstance(source, bytes) else source.stat().st_size
            if size > MAX_CAPTURE_MIB * MIB + REPLAY_OVERHEAD + 65536:
                raise SessionError("Session bundle exceeds its size limit")
            with ZipFile(BytesIO(source) if isinstance(source, bytes) else source) as archive:
                entries = archive.infolist()
                names = {entry.filename for entry in entries}
                if (len(entries) > 18 or len(names) != len(entries)
                        or not {"manifest.json", "session.json"} <= names
                        or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}\.(json|tar)", entry.filename)
                               or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) for entry in entries)
                        or any(archive.getinfo(name).file_size > METADATA_LIMIT for name in ("manifest.json", "session.json"))):
                    raise SessionError("Session bundle contains unsafe or oversized entries")
                manifest = json.loads(archive.read("manifest.json"))
                spec = normalize(json.loads(archive.read("session.json")))
                limit = bundle_limit(spec)
                if size > limit + 65536 or sum(entry.file_size for entry in entries) > limit:
                    raise SessionError("Session bundle exceeds its size limit")
                files = manifest["files"]
                expected = {tree["source"]["archive"]: tree["source"]["sha256"] for tree in spec["trees"]}
                if (manifest.get("schema") != "opencti.session-bundle/v1"
                        or names != set(files) | {"manifest.json"} or manifest["attempt_id"] != spec["attempt_id"]
                        or set(files) != set(expected) | {"session.json"}
                        or any(files[name] != digest for name, digest in expected.items())
                        or "archive" in spec["image"]):
                    raise SessionError("Portable spec and archive identities differ")
                for name, digest in files.items():
                    copy_verified(archive, archive.getinfo(name), target / name, digest)
        except (BadZipFile, OSError, KeyError, AttributeError, TypeError, ValueError, RecursionError) as exc:
            raise SessionError("The portable session bundle is invalid or incomplete") from exc
        yield target / "session.json"
