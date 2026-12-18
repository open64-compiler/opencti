"""Compatibility input for the Python Classic operator tools."""

import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def read_input(mode, path):
    # The administrator-side reader handles supported declarative Classic
    # inputs and preserves the trusted compatibility route for other formats.
    result = subprocess.run([str(ROOT / "tools/export-classic-schedule"), mode,
                             str(path.absolute())], stdout=subprocess.PIPE, check=True)
    return json.loads(result.stdout)
