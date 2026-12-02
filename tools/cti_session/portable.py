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

from .capture import SessionError, normalize

BUNDLE_LIMIT = 16 * 1024 * 1024


def document(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def bundle_bytes(schema, metadata, members):
    files = {name: sha256(data).hexdigest() for name, data in members.items()}
    manifest = document({"schema": schema, **metadata, "files": files})
    if sum(map(len, members.values())) + len(manifest) > BUNDLE_LIMIT:
        raise SessionError("Session bundle exceeds its size limit")
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(ZipInfo("manifest.json"), manifest)
        for name, content in sorted(members.items()):
            archive.writestr(ZipInfo(name), content)
    return output.getvalue()


@contextmanager
def unpack_bundle(source):
    """Verify every member before writing fixed filenames to a private directory."""
    try:
        size = len(source) if isinstance(source, bytes) else source.stat().st_size
        if size > BUNDLE_LIMIT + 65536:
            raise SessionError("Session bundle exceeds its size limit")
        with ZipFile(BytesIO(source) if isinstance(source, bytes) else source) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if (len(entries) > 18 or len(names) != len(entries)
                    or sum(entry.file_size for entry in entries) > BUNDLE_LIMIT
                    or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}\.(json|tar)", entry.filename)
                           or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) for entry in entries)):
                raise SessionError("Session bundle contains unsafe or oversized entries")
            manifest = json.loads(archive.read("manifest.json"))
            if manifest.get("schema") != "opencti.session-bundle/v1" or names != set(manifest["files"]) | {"manifest.json"}:
                raise SessionError("Expected a complete original session bundle")
            files = {name: archive.read(name) for name in manifest["files"]}
            if any(sha256(data).hexdigest() != manifest["files"][name] for name, data in files.items()):
                raise SessionError("Session bundle member digest mismatch")
            spec = normalize(json.loads(files["session.json"]))
            expected = {tree["source"]["archive"]: tree["source"]["sha256"] for tree in spec["trees"]}
            if (manifest["attempt_id"] != spec["attempt_id"] or set(files) != set(expected) | {"session.json"}
                    or any(sha256(files[name]).hexdigest() != digest for name, digest in expected.items())
                    or "archive" in spec["image"]):
                raise SessionError("Portable spec and archive identities differ")
    except (BadZipFile, OSError, KeyError, AttributeError, TypeError, ValueError) as exc:
        raise SessionError("The portable session bundle is invalid or incomplete") from exc
    with TemporaryDirectory(prefix="opencti-capsule-") as directory:
        target = Path(directory)
        for name, content in files.items():
            (target / name).write_bytes(content)
        yield target / "session.json"
