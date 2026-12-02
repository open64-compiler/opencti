"""Run generated MLA host code and compare with the retained FT19 FP64 oracle."""

import importlib.util
import json
from pathlib import Path
import sys

from validate_mla_gpu import check_output


def bridge(path):
    spec = importlib.util.spec_from_file_location("retained_common_high", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.execute


def main(action, data, oracle):
    references = sorted(oracle.glob("*.reference.json"))
    if not references:
        raise ValueError("The retained MLA oracle files are unavailable")
    report = []
    if action == "run":
        execute = bridge(Path("run_common_high_review.py"))
        manifest = json.loads(Path("freshly-lowered.json").read_bytes())
    for reference in references:
        case = reference.name.removesuffix(".reference.json")
        binary = Path(f"{case}.actual.bin")
        if action == "run":
            raw = (data / f"{case}.inputs.bin").read_bytes()
            binary.write_bytes(execute(Path("short.so").resolve(), manifest, raw))
            continue
        try:
            result = check_output(reference, binary)
        except ValueError as exc:
            mismatch = str(exc) in {"incorrect infinity class/sign", "CUDA result differs from FP64 reference"}
            result = {"status": "FAIL" if mismatch else "ERROR", "detail": str(exc)}
        oracle_spec = json.loads(reference.read_bytes())
        report.append({"case": case, "rtol": oracle_spec["rtol"], "atol": oracle_spec["atol"], **result})
    if action == "compare":
        Path("comparisons.json").write_text(json.dumps(report, indent=2) + "\n")
        statuses = {row["status"] for row in report}
        return 2 if "ERROR" in statuses else int("FAIL" in statuses)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("run", "compare"):
        raise SystemExit(2)
    sys.exit(main(sys.argv[1], Path(sys.argv[2]).parent, Path(sys.argv[3]).parent))
