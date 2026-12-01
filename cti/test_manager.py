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



def collect_artifacts(directory, filenames, *, single_link=False):
    files = {}
    for label, filename in filenames.items():
        path = directory / filename
        try:
            details = path.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISREG(details.st_mode) and details.st_size <= 1024 * 1024
                and (not single_link or details.st_nlink == 1)):
            files[label] = path.read_bytes()
    return files


def run_arguments(unit, filenames):
    argv = ["/opt/cti/bin/TM.pl", "-nod", "-nomail", "-f", "/cti-input/run.opt",
            "-w", "/cti-output/work", "-l", "/cti-output/summary.log"]
    overrides = {
        "CTI_GROUPS": "/cti-input/groups", "SELECTIONS": unit, "TESTS": " ".join(filenames),
        "CC": "/opt/open64/bin/opencc", "CXX": "/opt/open64/bin/openCC", "FC": "/opt/open64/bin/openf90",
        "CLEAN": "false", "SEND_LOG": "false", "CTI_REPORT_PASSES": "true",
    }
    for key, value in overrides.items():
        argv += ["-x", f"{key}={value}"]
    return argv + ["run"]


def completed_unit(result_dir, unit, stems, max_file_bytes=None):
    def read(path):
        if max_file_bytes is None:
            return path.read_bytes()
        details = path.lstat()
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1 or details.st_size > max_file_bytes:
            raise ValueError("Test Manager returned an invalid output file")
        return path.read_bytes()

    results = {}
    known_tags = {line.split("@", 1)[0] for line in RESULT_TYPES.read_text().splitlines()
                  if line and not line.startswith("#") and "@" in line}
    log = read(result_dir / "summary.log")
    counts = re.findall(COUNTS, log)
    if not counts or b"# End Time was" not in log:
        raise ValueError(f"Test Manager did not finish {unit}")
    directory = result_dir / "work" / unit
    if result_dir.resolve() not in directory.resolve().parents:
        raise ValueError("Test Manager work directory is outside its output root")
    observed = {path.stem: path for path in directory.glob("*.result") if not path.is_symlink()}
    if observed.keys() != stems.keys():
        raise ValueError(f"Test Manager did not return exactly the requested tests in {unit}")
    passed = 0
    for stem, filename in stems.items():
        tag = read(observed[stem]).decode().strip()
        if tag not in known_tags or tag in UNAVAILABLE or tag.endswith("InternalError") or tag.startswith("CopyFail"):
            raise ValueError(f"{unit}/{filename} is not comparable ({tag or 'missing result'})")
        passed += tag == "SuccessExec"
        artifacts = collect_artifacts(directory, {
            "actual.out": stem + ".out", "comparison.diff": stem + ".out.diff",
            "compiler.stderr": stem + ".err", "compile.sh": stem + ".compile.sh",
            "link.sh": stem + ".link.sh", "run.sh": stem + ".run.sh",
        }, single_link=max_file_bytes is not None)
        results[f"{unit}/{filename}"] = (tag, artifacts)
    if tuple(map(int, counts[-1])) != (len(stems), passed, len(stems) - passed, 0):
        raise ValueError(f"Test Manager summary disagrees with the case results in {unit}")
    return results, log
