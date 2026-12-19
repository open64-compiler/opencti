"""Publish reservation notices locally. Delivery requires an explicit operator command."""
import argparse
from email.message import EmailMessage
from email.utils import formatdate
import fcntl
import os
from pathlib import Path
import re
import subprocess

from .store import atomic_write


def private(path):
    info = path.lstat()
    if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Expected a private dTM mail spool")


def publish(directory, row, event, address):
    directory.mkdir(mode=0o700, exist_ok=True)
    private(directory)
    key = row["operation"] + "-" + event
    path = directory / (key + ".eml")
    if path.exists() or path.with_suffix(".sent").exists():
        return
    message = EmailMessage()
    message["To"] = address
    message["From"] = "dTM <dtm@localhost>"
    message["Date"] = formatdate(row["started" if event == "active" else "ended"], usegmt=True)
    message["Message-ID"] = f"<{key}@dtm.localhost>"
    message["Subject"] = f"dTM reservation {event} on {row['machine']}"
    message.set_content(f"Operation {row['operation']} on {row['machine']} is {event}.\n"
                        f"Reason: {row['reason']}\nCheck current status before use.\n")
    atomic_write(path, message.as_bytes(), mode=0o600)


def deliver(root, sendmail):
    """Hand ready messages to a site MTA. Keep failed submissions for retry."""
    if not sendmail.is_absolute():
        raise ValueError("Specify the absolute path of the local sendmail executable")
    private(root)
    directory = root / "reservation-mail"
    if not directory.exists():
        return 0
    private(directory)
    count = 0
    with (directory / ".delivery.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in sorted(directory.glob("*.eml"), key=lambda p: p.lstat().st_mtime_ns):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.eml", path.name):
                continue
            private(path)
            with path.open("rb") as message:
                subprocess.run([sendmail, "-i", "-t"], stdin=message, timeout=30, check=True)
            path.rename(path.with_suffix(".sent"))
            count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", required=True, type=Path, help="private controller spool")
    parser.add_argument("--sendmail", required=True, type=Path, help="absolute path to the local mail transport")
    args = parser.parse_args()
    try:
        print(f"Submitted {deliver(args.pool, args.sendmail)} notices")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Reservation delivery failed: {exc}\n")
