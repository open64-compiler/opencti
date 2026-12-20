#!/usr/bin/python3
"""Exercise the tutorial adapter contract with a tiny C program, without SPEC."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

action, profile = sys.argv[1:]
assert json.loads(Path(profile).read_text()) == {
    "installation": "example-cpu2017-installation", "benchmark": "505.mcf_r",
    "size": "test", "tune": "base", "iterations": 1, "copies": 1,
}
assert os.environ["CC"] == "/usr/bin/gcc"
subprocess.run(["/opt/site/bin/prep", action], check=True)

template = Path("/opt/cpu2017-config-template")
config = Path("/opt/cpu2017/config")
site = config / "site.cfg"
backup = config / "site.cfg.bak"
binary = Path("/tmp/cpu2017-work/example")
assert config.resolve() == Path("/tmp/cpu2017-config")
for directory in (config, binary.parent):
    assert directory.stat().st_mode & 0o777 == 0o700, directory
assert site.stat().st_mode & 0o077 == 0
flags = (config / ".flags").read_text().strip()
assert flags == "-O0"

# Model a suite updating its configuration after building a fresh executable.
if action == "build":
    assert not backup.exists() and not binary.exists()
    assert site.read_bytes() == (template / "site.cfg").read_bytes()
    token = uuid.uuid4().hex
    source = f'#include <stdio.h>\nint main(void) {{ return puts("{token}") < 0; }}\n'
    subprocess.run([os.environ["CC"], flags, "-x", "c", "-", "-o", binary],
                   input=source, text=True, check=True)
    shutil.copyfile(site, backup)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    site.write_text(f"include=.flags\nHASH={digest}\n")
elif action == "validate":
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    assert site.read_text() == f"include=.flags\nHASH={digest}\n"
    token = subprocess.check_output([binary], text=True).strip()
else:
    raise ValueError(action)

assert backup.read_text() == (template / "site.cfg").read_text() == "include=.flags\n"
assert (template / ".flags").read_text() == "-O0\n"
if action == "validate":
    marker = Path("compare.results")
    mode = os.environ.get("STANDIN_MARKER", "regular")
    if mode == "regular":
        marker.touch(exist_ok=False)
    elif mode == "link":
        marker.symlink_to("profile.json")
    else:
        assert mode == "missing"
print(f"SPEC stand-in {action} {token}")
