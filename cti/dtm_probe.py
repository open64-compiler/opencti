"""Standard-library Linux worker telemetry, shared by both transports."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def elf_arch(header):
    if header[:6] != b"\x7fELF\x02\x01" or len(header) < 20:
        raise ValueError("Expected a little-endian 64-bit ELF object")
    return {62: "x86_64", 183: "aarch64", 243: "riscv64"}.get(int.from_bytes(header[18:20], "little"))


def compiler_arch(compiler="/usr/bin/gcc"):
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        obj = Path(root) / "probe.o"
        source = Path(root) / "probe.c"
        source.write_bytes(b"int probe(void) { return 0; }\n")
        subprocess.run([compiler, "-O2", "-c", str(source), "-o", str(obj)], timeout=8, check=True)
        return elf_arch(obj.read_bytes()[:20])


def topology():
    # Linux exposes the same sibling set for every hardware thread of a core.
    available = os.sched_getaffinity(0)
    groups = set()
    for cpu in available:
        with open("/sys/devices/system/cpu/cpu%d/topology/thread_siblings_list" % cpu) as f:
            siblings = f.read().strip()
            if not siblings:
                raise ValueError("Missing core topology")
            groups.add(siblings)
    return len(available), len(groups)


def sample(path='/', compiler='/usr/bin/gcc'):
    cpus, cores = topology()
    def cpu():
        with open('/proc/stat') as stream:
            return list(map(int, stream.readline().split()[1:9]))
    start = cpu()
    time.sleep(.20)
    end = cpu()
    total = sum(end) - sum(start)
    with open('/proc/meminfo') as stream:
        mem = {r[0][:-1]:int(r[1]) for r in map(str.split, stream)}
    fs = os.statvfs(path)
    return dict(compiler_arch=compiler_arch(compiler), idle=100*(end[3]-start[3])//total,
        memory_mib=mem['MemAvailable']//1024, disk_mib=fs.f_bavail*fs.f_frsize//1048576,
        swap_used=100*(mem['SwapTotal']-mem['SwapFree'])//max(1,mem['SwapTotal']),
        cpus=cpus, cores=cores)


if __name__ == '__main__':
    print(json.dumps(sample()))
