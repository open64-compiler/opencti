"""Build a fixed stock Test Manager invocation and reconcile its summary."""

from pathlib import Path
import re
import stat


RESULT_TYPES = Path(__file__).resolve().parents[1] / "conf/TestResultTypes.conf"
COUNTS = rb"(?m)^# TOTAL TESTS=(\d+),\s+PASS=(\d+),\s+FAIL=(\d+),\s+RUNNING=(\d+)$"
UNAVAILABLE = {
    "Missing", "Cancelled", "UnknownUnitOrGroup", "DebugDriverRun", "NoMasterOut", "NoMasterErr",
    "PreRunHookError", "PostRunHookError",
}
DEFAULT_OPTIONS = """\
export CTI_TARGET_COMPILER=OPENCC
export DATA_MODE=+DD64
export DATA_MODE_MAPPING='+DD64/-m64'
export CTI_OPT_SIGN=-
export OPT_LEVEL=0
export CTI_COMPILE_HOST_OS=Linux
export CTI_RUN_HOST_OS=Linux
export DTM_CPUARCH=x86_64
export DTM_OPSYS=Linux
export LANG=C LC_ALL=C
"""



def collect_artifacts(directory, filenames):
    files = {}
    for label, filename in filenames.items():
        path = directory / filename
        try:
            details = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(details.st_mode) and details.st_size <= 1024 * 1024:
            files[label] = path.read_bytes()
    return files


def run_arguments(unit, filenames, *, input_root="/cti-input", output_root="/cti-output", use_real_workdir=False):
    argv = ["/opt/cti/bin/TM.pl", "-nod", "-nomail", "-f", f"{input_root}/run.opt",
            "-w", f"{output_root}/work", "-l", f"{output_root}/summary.log"]
    overrides = {
        "CTI_GROUPS": f"{input_root}/groups", "SELECTIONS": unit, "TESTS": " ".join(filenames),
        "CC": "/opt/open64/bin/opencc", "CXX": "/opt/open64/bin/openCC", "FC": "/opt/open64/bin/openf90",
        "CLEAN": "false", "SEND_LOG": "false", "CTI_REPORT_PASSES": "true",
    }
    if use_real_workdir:
        overrides["DTM_USE_REAL_WORKDIR"] = "true"
    for key, value in overrides.items():
        argv += ["-x", f"{key}={value}"]
    return argv + ["run"]


def reconcile(log, unit, stems, tags):
    counts = re.findall(COUNTS, log)
    if not counts or b"# End Time was" not in log:
        raise ValueError(f"Test Manager did not finish {unit}")
    if tags.keys() != stems.keys():
        raise ValueError(f"Test Manager did not return exactly the requested tests in {unit}")
    known = {line.split("@", 1)[0] for line in RESULT_TYPES.read_text().splitlines()
             if line and not line.startswith("#") and "@" in line}
    for stem, tag in tags.items():
        if tag not in known or tag in UNAVAILABLE or tag.endswith("InternalError") or tag.startswith("CopyFail"):
            raise ValueError(f"{unit}/{stems[stem]} is not comparable ({tag or 'missing result'})")
    passed = sum(tag == "SuccessExec" for tag in tags.values())
    if tuple(map(int, counts[-1])) != (len(stems), passed, len(stems) - passed, 0):
        raise ValueError(f"Test Manager summary disagrees with the case results in {unit}")


def result_paths(stem):
    return {
        "actual.out": stem + ".out", "comparison.diff": stem + ".out.diff",
        "compiler.stderr": stem + ".err", "compile.sh": stem + ".compile.sh",
        "link.sh": stem + ".link.sh", "run.sh": stem + ".run.sh",
    }


def completed_unit(result_dir, unit, stems):
    log = (result_dir / "summary.log").read_bytes()
    directory = result_dir / "work" / unit
    if result_dir.resolve() not in directory.resolve().parents:
        raise ValueError("Test Manager work directory is outside its output root")
    tags = {path.stem: path.read_text().strip()
            for path in directory.glob("*.result") if not path.is_symlink()}
    reconcile(log, unit, stems, tags)
    return {f"{unit}/{filename}": (tags[stem], collect_artifacts(directory, result_paths(stem)))
            for stem, filename in stems.items()}, log


def completed_archive(files, unit, filename):
    """Read an exact case result without extracting Linux work paths on the host."""
    log = files.get("summary.log", b"")
    directory = f"work/{unit}/"
    stem = Path(filename).stem
    tags = {Path(name).stem: raw.decode().strip() for name, raw in files.items()
            if name.startswith(directory) and "/" not in name[len(directory):] and name.endswith(".result")}
    reconcile(log, unit, {stem: filename}, tags)
    artifacts = {label: files[directory + name] for label, name in result_paths(stem).items()
                 if directory + name in files and len(files[directory + name]) <= 1024 * 1024}
    return tags[stem], artifacts, log
