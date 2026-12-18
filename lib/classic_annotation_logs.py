"""Check live Classic summaries only for the failures being annotated."""
import os
import stat

from cti.classic_annotations import Context, conflict
from cti.classic_schedules import iter_summary_failures


def _revision(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def log_revision(path):
    """Return an inexpensive form revision without opening a summary."""
    try:
        revision = _revision(os.lstat(path))
        if revision and os.access(path, os.R_OK, follow_symlinks=False):
            return revision
    except (OSError, ValueError):
        pass
    return None


class ClassicContext(Context):
    """Classic edits read live summaries. Dashboard edits still verify export digests."""

    def verify(self, entries):
        selected = {}
        for entry in entries:
            path = entry["log"]
            if path not in self.cells:
                raise conflict("A selected log is outside the reference day.")
            selected.setdefault(path, {})[entry["test"]] = entry["type"]

        revisions = {path: log_revision(path) for path in selected}
        for path, expected in selected.items():
            if revisions[path] is None:
                raise conflict("A selected summary is missing, unreadable or linked.")
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                # Match the Classic cache reader's encoding and splitlines semantics.
                with os.fdopen(fd, encoding="latin-1") as stream:
                    if _revision(os.fstat(fd)) != revisions[path]:
                        raise conflict("A selected summary changed. Refresh the daily cache.")
                    lines = (line for raw in stream for line in raw.splitlines())
                    observed = {name: kind for name, kind in iter_summary_failures(lines) if name in expected}
            except OSError as exc:
                raise conflict("Could not read a selected summary. Check access and retry.") from exc
            if observed != expected:
                raise conflict("A selected failure no longer matches its summary. Refresh the daily cache.")

        # Also catch path replacements and changes while checking subsequent logs.
        if any(log_revision(path) != revision for path, revision in revisions.items()):
            raise conflict("A selected summary changed. Refresh the daily cache.")
