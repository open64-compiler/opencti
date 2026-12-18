"""Provide an isolated Git snapshot for parity tests of retired Perl commands."""

from functools import lru_cache
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import atexit

ROOT = Path(__file__).resolve().parents[1]
BASE = "e514eb87547a94fba1627e947185285682fafef1"


@lru_cache(maxsize=1)
def oracle_root():
    """Use an explicit read-only archive mount, or extract the pinned Git files."""
    supplied = os.environ.get("OPENCTI_PERL_ORACLE")
    if supplied:
        root = Path(supplied)
        if not (root / "Scripts/utils/diffCompare.pl").is_file():
            raise ValueError("OPENCTI_PERL_ORACLE must contain the archived Classic tree")
        return root
    scratch = TemporaryDirectory(prefix="opencti-retired-perl-")
    atexit.register(scratch.cleanup)
    root = Path(scratch.name)
    archive = subprocess.check_output(
        ["git", "archive", BASE, "Scripts", "bin", "dtm", "lib", "conf", "configure.pl"], cwd=ROOT
    )
    subprocess.run(["tar", "-xf", "-", "-C", root], input=archive, check=True)
    return root
