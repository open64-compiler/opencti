"""Read the configured dTM log paths and rotate them without renaming live files."""

import fcntl
import os
from pathlib import Path
import shutil
import stat
from tempfile import mkstemp
from xml.etree import ElementTree

DEFAULT_BYTES = 500_000_000
BACKUPS = 6


def configured_logs(config):
    root = ElementTree.parse(config).getroot()
    servers = root.findall("server")
    if root.tag != "dTM" or len(servers) != 1:
        raise ValueError("Expected one dTM server in the XML configuration")
    server = servers[0]
    home = server.findtext("dtmhome", "")
    if not home.strip():
        raise ValueError("The dTM XML configuration must specify dtmhome")
    paths = []
    for field in ("log", "errorlog"):
        value = server.findtext(field, "")
        if not value.strip():
            raise ValueError(f"The dTM XML configuration must specify {field}")
        # dtm.pl prefixes the XML names before attaching Java's output
        # streams. An initial slash in a name stays under that prefix.
        paths.append(Path(f"{home}/log/{value}"))
    return paths


def recycle(log, threshold, *, backups=BACKUPS):
    try:
        info = log.stat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected a regular dTM log: {log}")
    if info.st_size <= threshold:
        return

    with log.open("r+b") as live:
        # Both scheduler instances may reach the maintenance window. Keep
        # the live inode pinned and serialize rotation of this log.
        fcntl.flock(live, fcntl.LOCK_EX)
        if os.fstat(live.fileno()).st_size <= threshold:
            return

        generations = [log.with_name(f"{log.name}.{index}") for index in range(1, backups + 1)]
        existing = []
        for backup in generations:
            if backup.is_symlink() or (backup.exists() and not backup.is_file()):
                raise ValueError(f"Expected a regular dTM log backup: {backup}")
            if not backup.exists():
                break
            existing.append(backup)

        # Prepare the copy before changing generations. If copying fails,
        # the live descriptor and existing backups are still readable.
        descriptor, name = mkstemp(prefix=".dtm-log-", dir=log.parent)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as staged:
                shutil.copyfileobj(live, staged)
                os.fchmod(staged.fileno(), 0o664)
                staged.flush()
                os.fsync(staged.fileno())
            for source, target in reversed(list(zip(existing, generations[1:]))):
                source.replace(target)
            temporary.replace(generations[0])
            live.truncate(0)
        finally:
            temporary.unlink(missing_ok=True)
