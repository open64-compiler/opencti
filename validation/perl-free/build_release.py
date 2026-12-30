"""Package the supported native OpenCTI laptop runtime as a reproducible archive."""

import argparse
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.test_launcher import repository_tests
from cti.snapshots import archive_entries
from cti_regression import native_lno_schedule, native_local_schedule, native_sync_fetch_schedule, native_sync_schedule

DIRS = ("cti", "tools/cti_session", "tools/cti_reservation")
FILES = (
    "bin/TM.py",
    "dtm/bin/getlock.py", "dtm/bin/releaselock.py", "dtm/lib/dtm_reservation_client.py",
    "dtm/bin/dtm_runUTM.py", "dtm/lib/dtm_classic.py", "dtm/lib/dtm_admin.py", "dtm/lib/dtm_logs.py", "Scripts/drivers/meta-driver.py",
    "Scripts/utils/buildAuxiliaryModules.py",
    "cti_regression/README.md", "cti_regression/native_lno_schedule.py",
    "cti_regression/native_schedule.py", "cti_regression/native_sync_schedule.py",
    "cti_regression/native_sync_fetch_schedule.py",
    "cti_regression/native_local_schedule.py",
    "lib/cti_dashboard_metadata.py", "lib/cti_artifacts.py",
    "tools/cti-gpu", "tools/cti-session", "tools/cti-dashboard", "tools/setup-opencti",
    "tools/open64-rvcc", "tools/open64-rvcc.Dockerfile",
    "tools/qualify-runtime.py", "tools/native-worker.Dockerfile", "tools/dtm-provider.Dockerfile", "tools/dtm-provider-worker",
    "dtm/conf/dTM_conf.xml", "dtm/bin/dtm.py", "dtm/bin/cleanup_by_day.py", "tools/cti_reservation/README.md",
    "doc/guide/adding-tests.md", "doc/guide/adding-tests.html",
    "doc/guide/dtm-native-provider.md", "doc/guide/dtm-native-provider.html",
    "doc/guide/workstation-gpu.md", "doc/guide/workstation-gpu.html",
    "doc/guide/compiler-baselines.md", "doc/guide/compiler-baselines.html",
    "conf/TestLevelCustomizableOptions.conf", "conf/TestResultTypes.conf",
    "conf/SavedOptions.conf", "conf/UnsavedOptions.conf",
    "doc/guide/h20-gemm-quickstart.html", "doc/guide/installation.html",
    "validation/perl-free/README.md", "validation/test-launch/README.md",
)
LEGACY = {"cti/test_manager.py", "cti/docker_jobs.py", "cti/docker_collection.py", "cti/campaign_routes.py"}


def verify_perl_free_entry(name, raw):
    path = PurePosixPath(name.lower())
    filename = path.name
    if "cgi-bin" in path.parts or filename.endswith(("_cgi.py", ".php")):
        raise ValueError(f"Classic web handler in native release: {name}")
    perl_filename = filename.startswith("libperl.") or re.fullmatch(r"perl[0-9.]*", filename)
    perl_shebang = raw.startswith(b"#!") and b"perl" in raw.partition(b"\n")[0].lower()
    if filename.endswith((".pl", ".pm", ".cgi")) or perl_filename or perl_shebang:
        raise ValueError(f"Classic or Perl entry point in native release: {name}")


def verify_campaign_packet(name, packet):
    for path, entry in archive_entries(packet, allow_links=True).items():
        verify_perl_free_entry(f"{name}/{path}", entry.data or b"")


def release_files(root):
    runtime = (file for name in DIRS for file in (root / name).rglob("*.py"))
    web = (file for file in (root / "web").iterdir() if file.suffix in (".css", ".js", ".html"))
    pilot = (file for file in (root / "validation/h20-pilot").iterdir() if file.is_file() and not file.name.startswith("."))
    paths = {*runtime, *web, *pilot, *(root / name for name in FILES),
             root / "tools/cti_session/interactive.bash", *(root / "dtm/src").glob("*.java")}
    for path in sorted(paths):
        name = path.relative_to(root).as_posix()
        if name in LEGACY:
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a regular release file: {name}")
        mode = 0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644
        raw = path.read_bytes()
        verify_perl_free_entry(name, raw)
        yield name, raw, mode


def package(root, archive):
    files = list(release_files(root))
    catalog = json.dumps(repository_tests(root), sort_keys=True, indent=2).encode() + b"\n"
    files.append(("cti/release-tests.json", catalog, 0o644))
    for campaign in (native_lno_schedule, native_sync_schedule, native_sync_fetch_schedule):
        files.append((campaign.RELEASE_PACKET, campaign.git_packet(root), 0o644))
    for campaign in native_local_schedule.CAMPAIGNS.values():
        files.append((campaign.release_packet, campaign.git_packet(root), 0o644))
    for name, data, _ in files:
        if name.endswith(".tar"):
            verify_campaign_packet(name, data)
    files.append(("README.md", (root / "validation/perl-free/README.md").read_bytes(), 0o644))
    with archive.open("xb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|") as target:
            for name, data, mode in sorted(files):
                item = tarfile.TarInfo("opencti/" + name)
                item.mode, item.size = mode, len(data)
                target.addfile(item, BytesIO(data))
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checksum", action="store_true", help="write a SHA-256 sidecar beside the archive")
    parser.add_argument("--compare-ref", help="Compare against a full Git source archive")
    args = parser.parse_args()
    sidecar = args.output.with_name(args.output.name + ".sha256")
    if args.checksum and (sidecar.exists() or sidecar.is_symlink() or any(c.isspace() for c in args.output.name)):
        parser.error("A checksum requires a new sidecar and an archive filename without whitespace")
    count = package(ROOT, args.output)
    status = {"path": str(args.output), "files": count, "bytes": args.output.stat().st_size}
    if args.checksum:
        digest = sha256(args.output.read_bytes()).hexdigest()
        with sidecar.open("x", encoding="ascii") as stream:
            stream.write(f"{digest}  {args.output.name}\n")
        status.update(sha256=digest, checksum_file=str(sidecar))
    if args.compare_ref:
        source = subprocess.check_output(["git", "-C", str(ROOT), "archive", "--format=tar", args.compare_ref])
        status["full_source_gzip_bytes"] = len(gzip.compress(source, mtime=0))
        status["full_source_ref"] = args.compare_ref
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
