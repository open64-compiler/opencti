"""Read-only import of retained Phase 0 evidence into a private Phase 1 store."""

import argparse
import io
import json
from pathlib import Path, PurePosixPath
import re
import tarfile

from .contracts import REFERENCE_EXPORT, load_reference_export
from .records import StoreError
from .store import Store, canonical, sha256

REFERENCE_PIN = "c6e06a80c7ddb75587ec91d2d3c7b971250b9f7f"
ROOT = Path(__file__).resolve().parents[1]
PHASE0 = ROOT / "validation/phase0"
BINARY_LIMIT = 8 * 1024 * 1024
RESULTS = {"SuccessExec": "passed", "CompileErr": "failed", "ExecErr": "failed", "DiffPgmOut": "failed"}


def row(kind, key, data, digests=()):
    return {"kind": kind, "key": key, "version": 1, "data": data, "objects": list(digests)}


class Evidence:
    def __init__(self, path):
        self.path = path
        self.digests = json.loads((path / "SHA256SUMS.json").read_bytes())

    def read(self, name):
        path = self.path / name
        if path.is_symlink() or self.path.resolve() not in path.resolve().parents:
            raise StoreError("evidence path is outside its retained root")
        if not path.is_file() or path.stat().st_size > BINARY_LIMIT:
            raise StoreError(f"retained evidence is missing or too large: {name}")
        data = path.read_bytes()
        if sha256(data) != self.digests.get(name):
            raise StoreError(f"retained evidence digest does not match: {name}")
        return data

    def json(self, name):
        return json.loads(self.read(name))

    def provenance(self, name):
        return {"source": self.path.name, "path": name, "sha256": self.digests[name], "reference": REFERENCE_PIN}


def archive_files(raw, ignored_links=(), *, max_bytes=BINARY_LIMIT):
    """Return bounded regular member bytes, without materializing any paths."""
    files = {}
    size = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
        seen = set()
        for member in archive:
            name = member.name.rstrip("/")
            path = PurePosixPath(name)
            if (not name or path.is_absolute() or path.as_posix() != name or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/")) or not path.parts):
                raise StoreError("unsafe archive path")
            if name in seen:
                raise StoreError("duplicate archive member")
            seen.add(name)
            if member.isdir() or (member.issym() and name in ignored_links):
                continue
            if not member.isfile() or member.issparse():
                raise StoreError("archive contains a link or unsupported member")
            size += member.size
            if member.size < 0 or size > max_bytes or len(seen) > 4096:
                raise StoreError("archive exceeds bounded inspection limits")
            files[name] = archive.extractfile(member).read()
    return files


class Batch:
    def __init__(self):
        self.records = []
        self.objects = {}

    def data(self, value):
        digest = sha256(value)
        self.objects[digest] = value
        return digest

    def add(self, kind, key, data, digests=()):
        self.records.append(row(kind, key, data, digests))

    def artifact(self, key, files, missing=(), requirements=(), mounts=()):
        entries = [{"path": name, "required": True, "sha256": self.data(data)}
                   for name, data in sorted(files.items())]
        entries.extend({"path": name, "required": True, "sha256": None} for name in missing)
        self.add("manifest", key, {
            "state": "incomplete" if missing else "verified",
            "entries": entries, "requirements": list(requirements), "mounts": list(mounts),
        })


def log_context(raw):
    text = raw.decode("utf-8", errors="replace")
    compiler = re.search(r"(?m)^# COMPILER_VERSION --> (.*)$", text)
    started = re.search(r"(?m)^# Start time was (.*?) on ", text)
    options = dict(re.findall(r"(?m)^# (OPT_LEVEL|DATA_MODE|SELECTIONS)\\s*--> (.*)$", text))
    return {"compiler": compiler[1] if compiler else None,
            "started_at": started[1] if started else None, "options": options}


def import_reference(store, evidence):
    raw = evidence.read(REFERENCE_EXPORT)
    reference = load_reference_export(evidence.path)
    batch = Batch()
    export = batch.data(raw)
    for campaign in reference["campaigns"]:
        name = campaign["view"]
        batch.add("campaign", [name], {"label": name, "group": "reference",
                  "provenance": evidence.provenance(REFERENCE_EXPORT)}, [export])
        for run_id, day, order in (("previous", "wed", 1), ("partial", "thu", 2), ("current", "fri", 3)):
            path = f"worker/{name}/{day}/summary.log"
            log = evidence.read(path)
            is_partial = run_id == "partial"
            results = campaign.get(run_id, {})
            data = {"label": run_id, "slot": day, "order": order, "state": "incomplete" if is_partial else "completed",
                    "totals": results.get("counts"), "log_digest": batch.data(log),
                    "provenance": evidence.provenance(path), **log_context(log)}
            if is_partial:
                observed = evidence.read("worker/failures.html")
                if b"[ -1 / 1 / 0 / 0 ]" not in observed:
                    raise StoreError("expected retained partial-count observation")
                data["raw_counts"] = [-1, 1, 0, 0]
                data["normalization"] = "unreconciled"
                raw_counts_source = batch.data(observed)
                data["raw_counts_digest"] = raw_counts_source
                batch.add("run", [name, run_id], data, [data["log_digest"], raw_counts_source])
                continue
            batch.add("run", [name, run_id], data, [data["log_digest"]])
            oracle_path = f"worker/{name}/{day}/test-oracle.json"
            oracle = evidence.json(oracle_path)
            if results["counts"] != [oracle["total"], oracle["pass"], oracle["fail"]]:
                raise StoreError("reader totals differ from the retained test oracle")
            for filename, tag in sorted(oracle["observed"].items()):
                test_id = f"Regression/Reference/{filename}"
                key = [name, run_id, test_id, "original"]
                # Test identity is stable across both completed histories.
                batch.add("test", [name, test_id], {"label": test_id})
                verdict = RESULTS.get(tag, "unmapped")
                category = verdict
                if verdict == "failed":
                    category = ("known" if test_id in results["known"] else
                                "new" if test_id in results["new"] else "unchanged")
                batch.add("attempt", key, {
                    "label": filename, "status": verdict, "category": category, "raw_tag": tag,
                    "raw_reader_entry": results["cache"].get(test_id),
                    "expected_rejection": filename == "E.c",
                    "preservation": "unavailable",
                    "provenance": evidence.provenance(oracle_path),
                })
                batch.artifact(key, {"summary.log": log})
    return store.commit("phase0-reference-001", batch.records, batch.objects)


def import_ft11(store, evidence):
    batch = Batch()
    batch.add("campaign", ["ft11"], {"label": "FT11 result controls", "group": "controls"})
    executions = {entry["name"]: entry.get("returncode") for entry in evidence.json("worker/records.json")}
    cases = ("normal", "partial", "absent", "cancel", "terminated", "protocol-unknown")
    for order, case in enumerate(cases, 1):
        filename = f"worker/{case}/reconciliation.json"
        raw = evidence.read(filename)
        report = json.loads(raw)
        launcher_returncode = executions.get(case + "-tm")
        batch.add("run", ["ft11", case], {
            "label": case, "order": order, "state": "characterized", "totals": None,
            "raw_counts": report["counts"], "launcher_returncode": launcher_returncode,
            "provenance": evidence.provenance(filename),
        })
        for item in report["tests"]:
            name = item.get("test") or f"unit-{item['unit_id']}"
            key = ["ft11", case, name, "original"]
            batch.add("test", ["ft11", name], {"label": name})
            batch.add("attempt", key, {
                "label": name, "status": item["acceptance_status"], "category": item["status"],
                "raw_tag": item["effective_legacy_tag"], "raw_result": item,
                "launcher_returncode": launcher_returncode, "preservation": "inspection_only",
                "provenance": evidence.provenance(filename),
            })
            batch.artifact(key, {"reconciliation.json": raw})
    return store.commit("phase0-ft11-005", batch.records, batch.objects)


def regression_capture(files, unit, stem):
    work = f"original/work/Regression/{unit}/{stem}"
    group = f"fixtures/groups/Regression/{unit}"
    names = {
        "summary.log": "original/summary.log", "run.opt": "fixtures/phase0.opt",
        "source.c": f"{group}/Src/{stem}.c", "expected.out": f"{group}/Masters/{stem}.out",
        "compile.sh": work + ".compile.sh", "run.sh": work + ".run.sh", "compare.sh": work + ".compare-out.sh",
        "compiler.stderr": work + ".err", "actual.out": work + ".out", "comparison.diff": work + ".out.diff",
        "environment.env": work + ".env", "result.txt": work + ".result",
    }
    return {name: files[path] for name, path in names.items() if path in files}


def retained_requirements(evidence):
    name = "retained-large-artifacts.json"
    if name not in evidence.digests:
        return []
    return [{"name": path, "sha256": artifact["sha256"], "included": False}
            for path, artifact in sorted(evidence.json(name).items())]


def add_failure(batch, fixture, title, evidence, origin, files, *, tag, missing=(), requirements=(),
                mounts=(), detail=None):
    key = ["failures", fixture, title, "original"]
    batch.add("run", key[:2], {"label": fixture, "state": "captured", "totals": None,
                               "provenance": evidence.provenance(origin)})
    batch.add("test", [key[0], title], {"label": title})
    if "expected.out" in files:
        baseline_id = f"{fixture}-original"
        batch.add("baseline", [baseline_id], {"label": "Original captured master",
                                               "sha256": batch.data(files["expected.out"])},
                  [sha256(files["expected.out"])])
    else:
        baseline_id = None
    batch.add("attempt", key, {
        "label": title, "fixture": fixture, "status": "failed", "category": "captured",
        "raw_tag": tag, "preservation": "inspection_only", "baseline_id": baseline_id,
        "provenance": evidence.provenance(origin), **(detail or {}),
    })
    batch.artifact(key, files, missing, requirements, mounts)
    for phase, script in (("compile", "compile.sh"), ("run", "run.sh"), ("compare", "compare.sh")):
        if script in files:
            batch.add("phase", key + [phase], {"phase": phase, "recipe": script, "outcome": "recipe_retained"})


def import_failures(store, legacy):
    seed = Evidence(legacy / "run-002")
    archive = "original-evidence.tar.gz"
    # Stock CTI records absolute convenience links in its work tree.
    # Read the retained regular source/master copies instead of following them.
    aliases = {
        f"original/work/Regression/{unit}/{stem}{suffix}"
        for unit, stem in (("FT01", "compile_error"), ("FT02", "runtime_error"),
                           ("FT03", "output_mismatch"), ("FT03NoMaster", "absent_master"))
        for suffix in (".c", ".out.master")
    }
    files = archive_files(seed.read(archive), aliases)
    capture_digest = seed.digests[archive]
    work_path = "/capture/original/work"
    mounts = [
        {"id": "work", "destination": work_path, "read_only": False, "sha256": capture_digest},
        {"id": "source", "destination": "/fixtures", "read_only": False, "sha256": capture_digest},
    ]
    masters = sorted({str(PurePosixPath(name).parent) for name in files if "/Masters/" in name})
    mounts.extend({"id": f"baseline-{number}", "destination": "/" + path, "read_only": True,
                   "sha256": capture_digest} for number, path in enumerate(masters))
    batch = Batch()
    batch.add("campaign", ["failures"], {"label": "Retained failures", "group": "evidence"})
    for fixture, stem, tag, missing in (
        ("FT01", "compile_error", "CompileErr", ("actual.out",)),
        ("FT02", "runtime_error", "ExecErr", ()),
        ("FT03", "output_mismatch", "DiffPgmOut", ()),
    ):
        selected = regression_capture(files, fixture, stem)
        selected["runtime.json"] = seed.read("runtime.json")
        add_failure(batch, fixture, stem, seed, archive, selected, tag=tag, missing=missing,
                    requirements=retained_requirements(seed), mounts=mounts,
                    detail={"session_attempt": {"attempt_id": f"{seed.path.name}:Regression/{fixture}/{stem}",
                                                "cwd": f"{work_path}/Regression/{fixture}",
                                                "sha256": capture_digest}})

    ft18 = Evidence(legacy / "ft18-001")
    spec_name = "portable-kit/session.json"
    spec = ft18.json(spec_name)
    portable = ft18.read("portable-bundle.tar.gz")
    archive_content = archive_files(portable)
    for tree in spec["trees"]:
        source = tree["source"]
        if sha256(archive_content["portable-kit/" + source["archive"]]) != source["sha256"]:
            raise StoreError("FT18 portable tree digest mismatch")
    if any(tree["source"]["sha256"] != seed.digests[archive] for tree in spec["trees"]):
        raise StoreError("FT18 portable evidence differs from the retained FT03 capture")
    mounts = [{"id": tree["id"], "destination": tree["destination"], "read_only": tree["read_only"],
               "sha256": tree["source"]["sha256"]} for tree in spec["trees"]]
    work = next(tree for tree in spec["trees"] if tree["id"] == spec["work_tree"])
    selected = regression_capture(files, "FT03", "output_mismatch")
    selected.update({"session.json": ft18.read(spec_name), "portable-session.tar.gz": portable})
    add_failure(batch, "FT18", "portable output mismatch", ft18, "portable-bundle.tar.gz", selected,
                tag="DiffPgmOut", mounts=mounts, requirements=({"name": "runtime-image.tar", "image_id": spec["image"]["id"],
                                                "included": False},),
                detail={"session_attempt": {"attempt_id": spec["attempt_id"],
                                            "cwd": work["destination"] + "/" + spec["test_directory"],
                                            "sha256": work["source"]["sha256"]}})

    ft19 = Evidence(legacy / "ft19-001")
    inputs = archive_files(ft19.read("bundles/inputs.tar.gz"))
    summary = ft19.json("summary.json")
    selected = {
        "source.py": inputs["src/osprey/torch2whirl/python/tests/models/absorbed_mla.py"],
        "compiler.stderr": ft19.read("capture/lower-failure.stderr"),
        "compiler-commands.json": inputs["case/commands.json"],
        "runtime.json": ft19.read("capture/platform.json"),
        "reference.json": inputs["reference/original.reference.json"],
    }
    detail = {field: summary[field] for field in ("diagnostic_signal", "process_signal", "failure_returncode")}
    add_failure(batch, "FT19", "Open64 LNO compiler crash", ft19, "summary.json", selected,
                tag=summary["failure_class"], missing=("generated-program-output", "historical-IPL"),
                requirements=retained_requirements(ft19), detail=detail)
    batch.add("phase", ["failures", "FT19", "Open64 LNO compiler crash", "original", "compile"],
              {"phase": "compile", **detail})
    return store.commit("phase0-retained-failures", batch.records, batch.objects)


def import_phase0(store):
    return [
        import_reference(store, Evidence(PHASE0 / "reference/evidence/reference-001")),
        import_ft11(store, Evidence(PHASE0 / "legacy/evidence/ft11-005")),
        import_failures(store, PHASE0 / "legacy/evidence"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    args = parser.parse_args()
    target = args.state_dir.resolve()
    if target == ROOT or ROOT in target.parents:
        parser.error("store state must be outside the checkout")
    try:
        store = Store(target) if target.exists() else Store.create(target)
        print(canonical({"transactions": import_phase0(store)}).decode())
    except (OSError, ValueError, tarfile.TarError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
