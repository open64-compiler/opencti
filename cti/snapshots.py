"""Bounded, case-preserving input packets for local Docker runs."""

from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
import tarfile
from typing import NamedTuple, Optional

from .ingest import BINARY_LIMIT

MAX_INPUT_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 256
NAME = re.compile(r"[A-Za-z0-9_+.-]+")
TEST_PATH = re.compile(r"Regression(?:/[A-Za-z0-9_+.-]+){2,}")
ROOTS = {"groups", "dependencies", "initial-work"}
CONTROL_FILES = {"run.opt", "extra.opt", "source.patch", "dsl.json", "regression-suite.json"}
INPUT_ROOT = "/tmp/opencti/input"
OUTPUT_ROOT = "/tmp/opencti/output"
MOUNTS = (
    {"id": "retained-packet", "destination": "/cti-input", "read_only": True},
    {"id": "materialized-inputs", "destination": INPUT_ROOT, "read_only": False},
    {"id": "private-test-work", "destination": OUTPUT_ROOT, "read_only": False},
    {"id": "result-return", "destination": "/cti-output", "read_only": False},
)

EXECUTE = f"""\
set -euo pipefail
export LC_ALL=C
if ! mkdir /cti-output/started; then
    if test -f /cti-output/exit-code; then exit "$(cat /cti-output/exit-code)"; fi
    exit 125
fi
master=$1
comparison=$2
shift 2
mkdir -p {INPUT_ROOT} {OUTPUT_ROOT}
tar --no-same-owner -xf /cti-input/inputs.tar -C {INPUT_ROOT}
export OPENCTI_DEPENDENCIES={INPUT_ROOT}/dependencies
export OPENCTI_INITIAL_WORK={INPUT_ROOT}/initial-work
save_tail() {{
    local original="$1" target="$2"
    if test -f "$original" && ! test -L "$original"; then
        case "$(readlink -f -- "$original")" in
            {OUTPUT_ROOT}/work/*)
                # Test Manager can move or remove the stream while we sample it.
                if tail -c 65536 -- "$original" 2>/dev/null > "$target.tmp"; then
                    mv -- "$target.tmp" "$target"
                fi
                ;;
        esac
    fi
}}
prefix="{OUTPUT_ROOT}/${{comparison%.out.master}}"
# Regression Driver moves these files into the unit directory after the case exits.
active_prefix="$prefix/${{prefix##*/}}"
"$@" &
manager=$!
while kill -0 "$manager" 2>/dev/null; do
    save_tail "$active_prefix.out.1" /cti-output/partial.stdout
    save_tail "$active_prefix.out.2" /cti-output/partial.stderr
    save_tail "$active_prefix.err" /cti-output/partial.compiler.stderr
    sleep 0.2
done
status=0
wait "$manager" || status=$?
cd {OUTPUT_ROOT}
rm -f -- used-master.out
if test -L "$comparison" && test "$(readlink -f -- "$comparison")" = "$master" &&
    test -f "$master" && ! test -L "$master"; then
    cp -- "$master" used-master.out
fi
(
    if test -f used-master.out; then printf 'used-master.out\\0'; fi
    if test -f summary.log && ! test -L summary.log; then printf 'summary.log\\0'; fi
    if test -d work && ! test -L work; then find work -type f -print0; fi
) | tar --null --no-recursion --hard-dereference -T - -cf /cti-output/results.tar.tmp
mv -- /cti-output/results.tar.tmp /cti-output/results.tar
checksum=$(sha256sum /cti-output/results.tar)
printf '%s\\n' "${{checksum%% *}}" > /cti-output/results.sha256.tmp
mv -- /cti-output/results.sha256.tmp /cti-output/results.sha256
printf '%s\\n' "$status" > /cti-output/exit-code.tmp
mv -- /cti-output/exit-code.tmp /cti-output/exit-code
exit "$status"
"""


class Entry(NamedTuple):
    mode: int
    data: Optional[bytes]
    link: Optional[str] = None


def test_paths(test):
    """Resolve the stock regression source and master layout for an exact filename."""
    if (not isinstance(test, str) or len(test) > 160 or not TEST_PATH.fullmatch(test)
            or any(part in (".", "..") for part in test.split("/"))):
        raise ValueError("Expected an exact Regression/unit/test path")
    unit, filename = test.rsplit("/", 1)
    stem = Path(filename).stem
    if stem == filename or filename.startswith("."):
        raise ValueError("The selected regression must have a named source extension")
    return unit, filename, f"groups/{unit}/Src/{filename}", f"groups/{unit}/Masters/{stem}.out"


def read_regular(path, limit=BINARY_LIMIT):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
            raise ValueError("Expected a bounded single-link regular archive")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if (len(data) > limit or len(data) != before.st_size
                or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError("The archive changed while being read or exceeded its limit")
        return data


def link_destination(name, link):
    if (not link or len(link.encode()) > 200 or link.startswith("/") or
            any(not NAME.fullmatch(part) for part in link.split("/"))):
        raise ValueError(f"Undeclared snapshot link target: {name} -> {link}")
    destination = posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
    if destination.split("/")[0] != name.split("/")[0]:
        raise ValueError(f"Undeclared snapshot link target: {name} -> {link}")
    return destination


def archive_entries(raw, *, allow_links=False):
    """Read only normalized relative directories and regular files. Keep case in the keys."""
    entries = {}
    size = 0
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as archive:
        for member in archive:
            name = member.name
            parts = name.split("/")
            if (name in entries or len(entries) >= MAX_ENTRIES or len(name.encode()) > 200
                    or any(not NAME.fullmatch(part) or part in (".", "..") for part in parts)
                    or (parts[0] not in ROOTS and name not in CONTROL_FILES)
                    or member.mode & 0o7000):
                raise ValueError("Invalid or duplicate input archive path")
            if member.isdir() and parts[0] in ROOTS and member.size == 0:
                entries[name] = Entry(member.mode & 0o777, None)
                continue
            if allow_links and member.issym() and parts[0] in ROOTS and len(parts) > 1:
                entries[name] = Entry(0o777, None, member.linkname)
                continue
            if not member.isfile() or member.issparse() or (len(parts) == 1 and name in ROOTS):
                raise ValueError("Input archives may contain regular files and directories only")
            size += member.size
            if member.size < 0 or size > MAX_INPUT_BYTES:
                raise ValueError("Input archive exceeds the expanded size limit")
            entries[name] = Entry(member.mode & 0o777, archive.extractfile(member).read())
    for name in entries:
        path = name.rpartition("/")[0]
        while path:
            if path in entries and (entries[path].data is not None or entries[path].link is not None):
                raise ValueError("Input archive path is nested below a regular file")
            path = path.rpartition("/")[0]
    for name, entry in entries.items():
        if entry.link is None:
            continue
        target = entries.get(link_destination(name, entry.link))
        if target is None or target.data is None or target.link is not None:
            raise ValueError(f"Missing regular dependency for snapshot link: {name} -> {entry.link}")
        entries[name] = Entry(target.mode, target.data, entry.link)
    return entries


def work_links(raw):
    """Return archived work links whose targets are retained regular files."""
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as archive:
        members = archive.getmembers()
    links = {item.name: item.linkname for item in members if item.issym()}
    regular = {item.name for item in members if item.isfile() and not item.issparse()}
    for name, link in links.items():
        if (not name.startswith("work/") or link_destination(name, link) not in regular
                or any(parent.as_posix() in links for parent in PurePosixPath(name).parents)):
            raise ValueError(f"Missing regular dependency for work link: {name} -> {link}")
    if any(parent.as_posix() in links for name in regular for parent in PurePosixPath(name).parents):
        raise ValueError("Work archive contains a file beneath a symbolic link")
    return links


def pack(entries):
    """Use fixed archive metadata so identical entries produce identical packet bytes."""
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, entry in sorted(entries.items()):
            item = tarfile.TarInfo(name)
            item.mode = entry.mode
            if entry.link is not None:
                item.type = tarfile.SYMTYPE
                item.linkname = entry.link
                archive.addfile(item)
            elif entry.data is None:
                item.type = tarfile.DIRTYPE
                archive.addfile(item)
            else:
                item.size = len(entry.data)
                archive.addfile(item, BytesIO(entry.data))
    return output.getvalue()


def file_bytes(entries, name):
    if name not in entries or entries[name].data is None:
        raise ValueError(f"Required snapshot input is unavailable: {name}")
    return entries[name].data
