"""Audit a Linux container filesystem and optionally strip retired assets during an image build."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


NAMES = re.compile(r"(?:perl(?:[0-9.]+)?|libperl[.]so.*|.*[.](?:pl|pm|plx|perl))", re.I)
ENGINE = re.compile(rb"(?:^|[/\s])perl[0-9.]*(?:\s|$)", re.I)


def inventory(root):
    """Inspect regular files and links, without traversing bind-mounted kernel trees."""
    def inaccessible(error):
        raise error

    for current, dirs, names in os.walk(root, onerror=inaccessible):
        if Path(current) == root:
            dirs[:] = [item for item in dirs if item not in ("proc", "dev", "sys")]
        for name in names:
            path = Path(current) / name
            if NAMES.fullmatch(name):
                yield path
            elif not path.is_symlink() and path.is_file():
                with path.open("rb") as stream:
                    if stream.read(2) == b"#!" and ENGINE.search(stream.readline(4096)):
                        yield path


def installed():
    status = Path("/var/lib/dpkg/status")
    if status.is_file():
        for record in status.read_text().split("\n\n"):
            name = record.partition("\n")[0].removeprefix("Package: ")
            if (name in {"perl", "perl-base"} or name.startswith(("libperl", "perl-modules-"))) and (
                    "Status: install ok installed" in record):
                yield name


def prepare():
    # Only the disposable intermediate stage places this file at the designated location.
    if (Path(__file__).resolve() != Path("/tmp/cti-image-preparation.py")
            or os.geteuid() != 0 or os.environ.get("CTI_IMAGE_BUILD") != "intermediate"):
        raise SystemExit("Preparation is restricted to a Docker build stage")
    packages = list(installed())
    if packages:
        subprocess.run(["dpkg", "--force-remove-essential", "--force-depends",
                        "--purge", *packages], check=True, env={**os.environ,
                        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "DEBIAN_FRONTEND": "noninteractive"})
    for path in inventory(Path("/")):
        path.unlink()
    for pattern in ("usr/share/perl*", "usr/lib/*/perl*", "usr/local/lib/perl*", "var/lib/apt/lists"):
        for folder in Path("/").glob(pattern):
            if folder.is_dir() and not folder.is_symlink():
                shutil.rmtree(folder)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--prepare", action="store_true", help="build stage only")
    if cli.parse_args().prepare:
        prepare()
    findings = [str(path) for path in inventory(Path("/"))]
    packages = list(installed())
    print(json.dumps({"runtime_files": findings, "runtime_packages": packages}))
    if findings or packages or shutil.which("perl"):
        raise SystemExit("Perl runtime assets found")
