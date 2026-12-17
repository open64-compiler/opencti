"""Compatibility input for the Python Classic operator tools."""

import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def read_input(mode, path):
    # These are trusted Classic inputs with executable Perl syntax. Use the
    # existing administrator-side export and keep command logic in Python.
    result = subprocess.run([os.environ.get("CTI_PERL") or "perl",
                             str(ROOT / "tools/export-classic-schedule"), mode,
                             str(path.absolute())], stdout=subprocess.PIPE, check=True)
    return json.loads(result.stdout)
