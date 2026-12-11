"""Bounded receipt reads and atomic writes for the local dTM spool."""

import json

from .snapshots import read_regular
from .store import StoreError, atomic_write, canonical


def read(path):
    return json.loads(read_regular(path, limit=16 * 1024))


def write(path, value):
    atomic_write(path, canonical(value), mode=0o600)


def agrees(path, value):
    """Persist a receipt or verify the receipt already on disk."""
    if path.exists():
        if read(path) != value:
            raise StoreError("dTM receipt conflicts with the retained job")
    else:
        write(path, value)
