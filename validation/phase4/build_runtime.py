"""Package existing Open64 Linux/amd64 DSL build products into a local worker image."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

DRIVER = (
    "driver/openpy", "be/be", "be/be.so", "wopt/wopt.so", "lno/lno.so", "ipl/ipl.so", "cg/cg.so",
    "whirl2c/whirl2c", "whirl2c/whirl2c.so", "whirl2c/whirl2c_tensor_source",
    "whirl2c/open64_tensor_reference.cuh",
)
NATIVE = ("ir_tools/ir_b2a", "torch2whirl/torch2whirl", "torch2whirl/python")
PYTHON = Path("osprey/torch2whirl/python/open64_dsc")
DOCKERFILE = """\
ARG BASE
FROM ${BASE}
COPY build /build
COPY src /src
COPY pytorch /pytorch
COPY provenance.json /opt/open64-dsl/provenance.json
ENV PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ENV PYTHONPATH=/pytorch:/build/osprey/targdir/torch2whirl/python:/src/osprey/torch2whirl/python
ENV LD_LIBRARY_PATH=/build/osprey/targdir/be:/build/osprey/targdir/wopt:/build/osprey/targdir/lno:/build/osprey/targdir/ipl:/build/osprey/targdir/whirl2c:/build/osprey/targdir/cg
RUN ln -s ../be/be /build/osprey/targdir/whirl2c/whirl2c_be && \
    ln -s ../be/be.so /build/osprey/targdir/whirl2c/be.so && \
    /usr/bin/python3 -B -c 'import torch, open64_dsc._whirl; print(torch.__version__)' && /usr/bin/gcc --version
"""


def copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        shutil.copy2(source, target)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def stage(args, folder, base_id):
    compiler = args.build / "osprey/targdir"
    native = args.native_build / "osprey/targdir"
    target = folder / "build/osprey/targdir"
    for name in DRIVER:
        copy(compiler / name, target / name)
    for name in NATIVE:
        copy(native / name, target / name)
    lowerer = args.lowerer or native / "ir_tools/tensor_kernel_lower"
    if lowerer.is_file():
        copy(lowerer, target / "ir_tools/tensor_kernel_lower")
    elif args.lowerer:
        raise ValueError("The requested tensor lowerer is unavailable")
    # These are the public WHIRL-to-C runtime headers selected by generated C.
    include = compiler / "include"
    for header in sorted(include.glob("*.h")):
        source = header
        if header.is_symlink() and not header.exists():
            origin = header.readlink()
            if not origin.is_relative_to("/src"):
                continue
            source = args.source / origin.relative_to("/src")
        if source.is_file():
            copy(source, target / "include" / header.name)
    copy(args.source / "osprey/include/whirl2c.h", target / "include/whirl2c.h")
    copy(args.source / PYTHON, folder / "src" / PYTHON)
    copy(args.pytorch, folder / "pytorch")
    revision = output("git", "-C", str(args.source), "rev-parse", "HEAD")
    artifacts = {}
    for item in sorted(folder.rglob("*")):
        if not item.is_file():
            continue
        sha = hashlib.sha256()
        with item.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        artifacts[item.relative_to(folder).as_posix()] = sha.hexdigest()
    provenance = {"schema": "opencti.open64-dsl-runtime/v1", "base_image": base_id,
                  "source_checkout_revision": revision, "files": artifacts}
    (folder / "provenance.json").write_text(json.dumps(provenance, sort_keys=True) + "\n")
    (folder / "Dockerfile").write_text(DOCKERFILE)
    return provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "native-build", "source", "pytorch"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--lowerer", type=Path, help="Optional separately built tensor_kernel_lower")
    parser.add_argument("--base", required=True, help="Locally cached linux/amd64 image with Python and GCC")
    parser.add_argument("--tag", required=True, help="Local tag for the resulting worker")
    parser.add_argument("--receipt", required=True, type=Path, help="Fresh local runtime receipt")
    args = parser.parse_args()
    if args.receipt.exists():
        parser.error("The receipt output already exists")
    base = output("docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", args.base)
    base_id, platform = base.split()
    if platform != "linux/amd64" or not re.fullmatch(r"sha256:[0-9a-f]{64}", base_id):
        parser.error("The locally cached base must be linux/amd64")
    with TemporaryDirectory(prefix="opencti-dsl-runtime-") as name:
        folder = Path(name)
        provenance = stage(args, folder, base_id)
        subprocess.run(["docker", "build", "--network", "none", "--pull=false", "--platform", "linux/amd64",
                        "--build-arg", f"BASE={args.base}", "--tag", args.tag, str(folder)], check=True)
    if output("docker", "image", "inspect", "--format", "{{.Id}}", args.base) != base_id:
        raise RuntimeError("The base tag changed during the runtime build")
    image = output("docker", "image", "inspect", "--format", "{{.Id}}", args.tag)
    with args.receipt.open("x") as stream:
        json.dump({"image": image, **provenance}, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(image)


if __name__ == "__main__":
    main()
