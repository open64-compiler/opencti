#!/usr/bin/env python3
"""Give the Classic Perf generator its captured source path in the native harness."""

import os
from pathlib import Path
import subprocess
import sys

unit, workspace = sys.argv[1:]
if unit != "Perf/ex1" or Path.cwd() != Path(workspace):
    raise SystemExit("Unexpected Perf workspace")
src = Path(os.environ["CTI_GROUPS"]) / unit / "Src"
recipe = Path("run.test.train.sh")
data = subprocess.check_output([src / "bin/run_utils/gen_spec_run_script.sh"],
                               env=dict(os.environ, UNITSRCPATH=str(src), SPECIN="test", SPECOUT="train"))
# Never clean up a previous run here. Makefile.perf itself rejects reused workspaces.
with recipe.open("xb") as stream:
    stream.write(data)
recipe.chmod(0o755)
