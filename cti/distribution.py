"""Capabilities of the installed OpenCTI distribution."""

from pathlib import Path

# The release archive supplies a Git-derived catalog in place of the full checkout.
CATALOG = Path(__file__).with_name("release-tests.json")
NATIVE_RELEASE = CATALOG.is_file()
