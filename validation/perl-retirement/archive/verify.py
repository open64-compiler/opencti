"""Export and verify retired validation sources without executing the Classic interpreter."""

import argparse
from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tarfile
import shutil
import sys
from tempfile import TemporaryDirectory


MANIFEST = Path(__file__).with_name("manifest.json")
ROOT = MANIFEST.resolve().parents[3]


def inventory():
    index = json.loads(MANIFEST.read_text())
    for group, pin in (
        ("experiment_files", "experiment_revision"),
        ("files", "revision"),
        ("replaced", "revision"),
        ("prior_files", "prior_revision"),
    ):
        for name, digest in index[group].items():
            yield name, index[pin], digest
    # FT18 captured a different version of some files at the same pathname.
    for name, item in index["capture_sources"].items():
        yield "capture/" + name, item["revision"], item["sha256"]


def export(archive):
    with archive.open("xb") as output, tarfile.open(fileobj=output, mode="w:gz") as out:
        for member, revision, expected in inventory():
            name = member.removeprefix("capture/")
            data = subprocess.check_output(["git", "show", f"{revision}:{name}"], cwd=ROOT)
            if sha256(data).hexdigest() != expected:
                raise ValueError(f"Git object mismatch for {name}")
            entry = tarfile.TarInfo(member)
            entry.size = len(data)
            entry.mode = 0o600
            out.addfile(entry, BytesIO(data))


def verify(archive, workspace=None):
    expected = {member: digest for member, _, digest in inventory()}
    seen = set()
    with tarfile.open(archive, "r|gz") as stream:
        for entry in stream:
            if (not entry.isfile() or entry.name in seen or entry.name not in expected
                    or entry.size > 8 * 1024 * 1024):
                raise ValueError(f"Unexpected entry {entry.name}")
            data = stream.extractfile(entry).read()
            if sha256(data).hexdigest() != expected[entry.name]:
                raise ValueError(f"Changed content for {entry.name}")
            seen.add(entry.name)
            if workspace is not None:
                name = entry.name.removeprefix("capture/")
                target = workspace / name
                if not target.resolve().is_relative_to(workspace):
                    raise ValueError(f"Unsafe receipt path {target}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(0o644)
    if seen != set(expected):
        raise ValueError(f"Missing entries: {sorted(set(expected) - seen)}")
    print(f"Verified {len(seen)} historical objects", flush=True)


def audit(archive):
    """Check the original evidence and mutation tests in a disposable tree."""
    with TemporaryDirectory(prefix="cti-offline-evidence-") as folder:
        workspace = Path(folder).resolve()
        phase = workspace / "validation/phase0"
        shutil.copytree(ROOT / "validation/phase0", phase, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        # Preserve the original checksums. Historical files are data, never launched.
        for name in ("cti", "tools/cti_session"):
            shutil.copytree(ROOT / name, workspace / name, ignore=shutil.ignore_patterns("__pycache__"))
        # Include recorded compiler inputs from the present suite. External
        # source versions are overlaid by the verified snapshot below.
        wrapper = Path("cti_groups/Applications/gsl-1.14/Src/Makefile.CTI")
        (workspace / wrapper).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / wrapper, workspace / wrapper)
        receipts = list(phase.glob("*/evidence/*/*source*hash*.json"))
        for receipt in receipts:
            for name in json.loads(receipt.read_text()):
                source = ROOT / name
                if not source.resolve().is_relative_to(ROOT):
                    raise ValueError(f"Receipt outside repository: {name}")
                if source.is_file() and not (workspace / name).exists():
                    target = workspace / name
                    if not target.resolve().is_relative_to(workspace):
                        raise ValueError(f"Unexpected source receipt path: {name}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
        verify(archive, workspace)
        # Git keeps the executable bit but cannot represent 0444 versus 0644.
        # Rebuild the recorded modes on the disposable copy only, after hashing.
        prior = next((phase / "reference/evidence").glob("*/previous-evidence-before.json"))
        for name, record in json.loads(prior.read_text()).items():
            file = phase / "legacy/evidence" / name
            if file.is_symlink() or not file.is_file() or "sha256" not in record:
                continue
            if record["mode"] == 0o444 and file.stat().st_mode & 0o777 == 0o644:
                if sha256(file.read_bytes()).hexdigest() != record["sha256"]:
                    raise ValueError(f"Unexpected content: {name}")
                file.chmod(0o444)
        for group in ("reference", "legacy"):
            subprocess.run([sys.executable, "-B", "-m", "unittest", "discover",
                            "-s", str(phase / group)], cwd=workspace, check=True, timeout=480)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--audit", action="store_true", help="run the original Phase 0 evidence checks")
    args = parser.parse_args()
    if args.export:
        export(args.archive)
    if args.audit:
        audit(args.archive)
    else:
        verify(args.archive)
