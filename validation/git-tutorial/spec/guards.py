"""Check the tutorial Makefile directly inside a disposable stand-in container."""

from pathlib import Path
import subprocess


def make(target, marker="regular", *, success=True):
    result = subprocess.run(
        ["make", "-f", "Makefile.CTI", target, "CC=/usr/bin/gcc", f"STANDIN_MARKER={marker}"],
        capture_output=True, text=True,
    )
    assert (result.returncode == 0) == success, result
    return result.stdout


make("compile")
summary = Path("compare.results")
for mode in ("missing", "link"):
    # The adapter succeeded. The wrapper must still refuse the invalid marker.
    assert "SPEC stand-in validate " in make("validate", mode, success=False)
    assert summary.is_symlink() == (mode == "link")
    summary.unlink(missing_ok=True)

make("validate")
assert summary.read_bytes() == b""
summary.unlink()
# Replacing the build-time configuration must invalidate this attempt.
config = Path("/opt/cpu2017/config/site.cfg")
config.write_bytes(config.with_suffix(".cfg.bak").read_bytes())
make("validate", success=False)
assert not summary.exists()
print("SPEC wrapper rejected missing and linked markers and a reset configuration.")
