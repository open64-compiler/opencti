"""Prepare an isolated Git baseline generation from verified Classic and native evidence."""

import base64
import json
from pathlib import PurePosixPath
import re
from tarfile import TarError

from .adapters.native_recipe import build_recipe
from .adapters.regression_suite import registration
from .adoption import MAX_FILE, checked_path, conflict, invalid
from .api import APIError
from .classic_details import COMPARISON_FAILURES, artifact_bytes, case_id, manifest_for
from .classic_failures import valid_digest
from .harness_result import verify_return
from .ingest import BINARY_LIMIT
from .store import sha256


def review_text(request, extra=()):
    if set(request) != {"reviewer", "reason", *extra}:
        invalid("Enter a reviewer and a reason for baseline promotion.")
    values = []
    for field, limit in (("reviewer", 100), ("reason", 500)):
        value = request[field]
        if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
                or any(not char.isprintable() for char in value.strip())):
            invalid(f"Use 1–{limit} printable characters for the {field}.")
        values.append(value.strip())
    return values


def manifest_bytes(name, artifacts, files):
    data = files[name]
    if artifacts.get(name) != sha256(data):
        raise ValueError(f"The captured comparison file could not be verified: {name}")
    return data


def filtered_evidence(recipe, test, entries):
    """Verify the qualified filter chain against the original native input packet."""
    declared = test.get("regression_extension", {})
    names = declared.get("output_filters")
    profile = registration(entries)
    if not names or profile["unit"] != test["unit"] or profile["cases"].get(test["name"]) != declared:
        conflict("classic_promotion_comparator", "Promotion requires an ordered filter chain from the qualified native suite.")
    original = {key: value for key, value in recipe.items() if key not in {"core_bytes", "capture_limit"}}
    if original != build_recipe(test, entries, native_only=True):
        conflict("classic_promotion_comparator", "The captured comparison recipe differs from the qualified native inputs.")
    filters = []
    for name in names:
        source = f"groups/{test['unit']}/Src/{name}"
        entry = entries[source]
        if (entry.data is None or entry.link is not None or not entry.mode & 0o100
                or [source, name] not in recipe["files"]):
            conflict("classic_promotion_comparator", f"Filter {name} must be a regular executable in the native input packet.")
        filters.append({"path": str(checked_path("cti_" + source)), "sha256": sha256(entry.data), "mode": 0o755})
    # qualified_comparison emits one filter per declared helper, then diff.
    commands = recipe["phases"][-1]["argv"]
    output = recipe["phases"][-2]["output"]
    compared = commands[-1][4]
    if len(commands) != len(names) + 1 or compared != commands[-2][-1] or compared != f"{output}.filter-{len(names)}":
        conflict("classic_promotion_comparator", "The native comparison must consume the final ordered filter result.")
    return compared, filters


def completed_step(step, code):
    return (type(step["returncode"]) is int and step["returncode"] == code and step["signal"] is None
            and not step["timed_out"] and step["launch_error"] is None and not step.get("cancelled"))


def captured_comparison(store, rows, attempt, native, baseline):
    """Bind the saved attempt, recipe, input packet and complete worker return."""
    key, saved = attempt["key"], attempt["data"]
    manifest = next(row["data"] for row in reversed(rows) if row["kind"] == "manifest" and row["key"] == key)
    if manifest.get("state") != "verified":
        raise ValueError("Expected a verified native artifact manifest")
    artifacts = {entry["path"]: entry["sha256"] for entry in manifest["entries"]}
    pin = next(row["data"] for row in reversed(rows)
               if row["kind"] == "pin" and row["key"] == ["native-retention:" + native])
    if (pin["sha256"] != saved["native_plan_id"] or pin["roles"]["expected.out"] != sha256(baseline)
            or pin["roles"]["inputs.tar"] != saved["native_replay"]["inputs_sha256"]):
        raise ValueError("Retained native baseline differs from its pin")
    recipe_digest = saved["native_dispatch"]["recipe_sha256"]
    if artifacts["recipe.json"] != recipe_digest:
        raise ValueError("Retained recipe differs from the dispatched recipe")
    recipe = json.loads(store.read_object(recipe_digest, max_bytes=BINARY_LIMIT))
    observation = store.read_object(artifacts["observation.json"], max_bytes=BINARY_LIMIT)
    archive = store.read_object(pin["roles"]["results.tar"], max_bytes=BINARY_LIMIT)
    report, files = verify_return(recipe, recipe_digest, observation, archive)
    if (report != saved["native_result"] or report["verdict"] != "failed" or report["tag"] != saved["raw_tag"]
            or len(report["phases"]) != len(recipe["phases"])
            or any(len(observed["steps"]) != len(phase["argv"])
                   for observed, phase in zip(report["phases"], recipe["phases"]))):
        raise ValueError("The saved native return does not confirm the complete comparison")
    return recipe, report, artifacts, files


def comparison_output(store, rows, attempt, native, test, entries, baseline):
    """Read the exact runtime file consumed by the saved comparison."""
    recipe, report, artifacts, files = captured_comparison(store, rows, attempt, native, baseline)
    saved = attempt["data"]
    phases = recipe["phases"]
    unit, stem = test["unit"], PurePosixPath(test["name"]).stem
    name = stem + ".out"
    master = name + ".master"
    command = ["/bin/bash", "-c", 'LC_ALL=C /usr/bin/diff -w -- "$1" "$2" > "$1.diff"',
               "opencti-diff", name, master]
    if (recipe["unit"] != unit or recipe["stem"] != stem or [phase["name"] for phase in phases]
            != ["compile", "link", "run", "compare"] or phases[2].get("output") != name
            or recipe.get("baseline") != {master: saved["native_replay"]["baseline_path"]}):
        conflict("classic_promotion_comparator", "Promotion requires a standard native output comparison.")
    compare = phases[-1]
    if compare.get("mode") == "filtered_compare":
        compared, filters = filtered_evidence(recipe, test, entries)
    elif compare.get("mode") == "exit_compare" and compare["argv"] == [command]:
        compared, filters = name, []
    else:
        conflict("classic_promotion_comparator", "Promotion requires a standard native output comparison.")
    if (any(observed["disposition"] != "continue"
            or not all(completed_step(step, 0) for step in observed["steps"]) for observed in report["phases"][:-1])
            or files[master] != baseline):
        raise ValueError("The saved native return does not confirm an output-only mismatch")
    final = report["phases"][-1]
    steps = final["steps"]
    if (final["disposition"] != "failed" or final["tag"] != "DiffPgmOut"
            or not completed_step(steps[-1], 1) or not all(completed_step(step, 0) for step in steps[:-1])):
        raise ValueError("The saved native return does not confirm a complete comparison")
    if filters:
        for helper in filters:
            helper_name = PurePosixPath(helper["path"]).name
            if sha256(manifest_bytes(helper_name, artifacts, files)) != helper["sha256"]:
                raise ValueError("The returned filter differs from the pinned native input")
        for output in [name, *(step[-1] for step in compare["argv"][:-2])]:
            manifest_bytes(output, artifacts, files)
    candidate = manifest_bytes(compared, artifacts, files)
    if candidate == baseline:
        raise ValueError("The captured native comparison input could not be verified")
    return name, compared, candidate, filters


def comparison_diagnostic(store, rows, attempt, native, test, entries, baseline, master_path):
    """Read the exact stderr from a qualified compile or link rejection."""
    recipe, report, artifacts, files = captured_comparison(store, rows, attempt, native, baseline)
    declared = test.get("regression_extension", {})
    profile = registration(entries)
    diagnostic = declared.get("diagnostic", {})
    name_of_phase = diagnostic.get("phase", "compile")
    linker = name_of_phase == "link"
    role = "linker" if linker else "compiler"
    stem = PurePosixPath(test["name"]).stem
    master = stem + ".err.master"
    name = stem + ".err"
    original = {key: value for key, value in recipe.items() if key not in {"core_bytes", "capture_limit"}}
    phases = recipe["phases"]
    expected_phases = ["compile", "link"] if linker else ["compile"]
    if (not diagnostic or profile["unit"] != test["unit"] or profile["cases"].get(test["name"]) != declared
            or original != build_recipe(test, entries, native_only=True)
            or recipe["unit"] != test["unit"] or recipe["stem"] != stem
            or recipe["baseline"] != {master: master_path}
            or recipe["files"] != [[test["sources"][0]["path"], test["name"]]]
            or [phase["name"] for phase in phases] != expected_phases
            or phases[-1]["mode"] != "diagnostic_baseline"
            or not phases[-1].get("compiler_phase") or len(phases[-1]["argv"]) != 1
            or phases[-1]["diagnostic"] != {"baseline": master, "exit_code": diagnostic["exit_code"]}
            or diagnostic["baseline"] != name):
        conflict("classic_promotion_comparator", f"Promotion requires the qualified {role} diagnostic comparison.")
    if linker:
        compiled = report["phases"][0]
        object_name = stem + ".o"
        object_bytes = manifest_bytes(object_name, artifacts, files)
        if (compiled["disposition"] != "continue" or compiled["tag"] is not None or not compiled["exit_check"]
                or len(compiled["steps"]) != 1 or not completed_step(compiled["steps"][0], 0)
                or compiled.get("crash") or compiled.get("diagnostic_signal") or not object_bytes
                or compiled.get("outputs") != {object_name: len(object_bytes)}):
            raise ValueError("The saved compilation must have succeeded before the linker rejection")
    observed = report["phases"][-1]
    step = observed["steps"][0]
    if not completed_step(step, diagnostic["exit_code"]):
        conflict("classic_promotion_diagnostic_exit", f"The {role} did not complete with the declared rejection exit.")
    if (observed["disposition"] != "failed" or observed["tag"] != "DiagnosticMismatch"
            or not observed["exit_check"] or observed.get("crash") or observed.get("diagnostic_signal")
            or step.get("crash") or manifest_bytes(master, artifacts, files) != baseline):
        raise ValueError("The saved native return does not confirm a complete negative diagnostic comparison")
    stderr_name, stdout_name = f"{name_of_phase}.0.stderr", f"{name_of_phase}.0.stdout"
    stderr = store.read_object(artifacts[stderr_name], max_bytes=MAX_FILE)
    stdout = store.read_object(artifacts[stdout_name], max_bytes=MAX_FILE)
    if (not stderr or stdout or stderr == baseline or step["stderr"] != stderr_name
            or step["stdout"] != stdout_name or manifest_bytes(name, artifacts, files) != stderr):
        raise ValueError(f"The captured diagnostic could not be verified against the {role} stderr")
    return name, stderr, diagnostic


def saved_working(pack, record, name):
    matches = [item for item in record["artifacts"] if item["role"] == "working"
               and item["name"] == name and item["status"] == "saved"]
    return artifact_bytes(pack, matches[0]) if len(matches) == 1 else None


def stock_commands(pack, record, name, author):
    script = saved_working(pack, record, name)
    lines = script.decode("utf-8", errors="replace").splitlines() if script is not None else []
    if not any(line.startswith(author) for line in lines):
        return []
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def classic_checked_compile(compile_script, filename, stem, negative):
    """Recognize a stock primary compiler invocation with an exit check."""
    if len(compile_script) != 14:
        return None
    remove = PurePosixPath(compile_script[6].split()[0])
    if not remove.is_absolute() or remove.name != "rm":
        return None
    tools = remove.parent
    operator, failure = ("=", "CompileBadPass") if negative else ("!=", "CompileErr")
    expected = [f". ./{stem}.env 2>/dev/null", 'INCLUDE=""', 'EXTRA_ARGS="$*"',
                f"ERRFILE=./{stem}.err", f"ERRFILE1=./{stem}.err.1", f"ERRFILE2=./{stem}.err.2",
                f"{tools}/rm -f $ERRFILE", f"{tools}/cp /dev/null $ERRFILE",
                "$CC $CC_OPTIONS $DATA_MODE_FLAG ${CTI_OPT_SIGN}O$OPT_LEVEL -c "
                f"$INCLUDE {filename} $EXTRA_ARGS 1> $ERRFILE1 2> $ERRFILE2",
                "RET=$?", "cat $ERRFILE1 $ERRFILE2 >> $ERRFILE", f"{tools}/rm -f $ERRFILE1 $ERRFILE2",
                f"if (test $RET {operator} 0) then echo {failure} > {stem}.result ; exit 1; fi", "exit 0"]
    return tools if compile_script == expected else None


def classic_negative_link(link_script, stem, tools):
    """Recognize the stock checked executable link of the primary object."""
    if len(link_script) != 10:
        return False
    expected = [f". ./{stem}.env 2>/dev/null", f"ERRFILE=./{stem}.err", f"ERRFILE1=./{stem}.err.1",
                f"ERRFILE2=./{stem}.err.2",
                "$CC $CC_OPTIONS $DATA_MODE_FLAG ${CTI_OPT_SIGN}O$OPT_LEVEL "
                f"-o ./{stem} {stem}.o $LIBS 1> $ERRFILE1 2> $ERRFILE2",
                "RET=$?", "cat $ERRFILE1 $ERRFILE2 >> $ERRFILE", f"{tools}/rm -f $ERRFILE1 $ERRFILE2",
                f"if (test $RET = 0) then echo LinkBadPass > {stem}.result ; exit 1; fi", "exit 0"]
    # The generator emits extra spaces when its optional search path is empty.
    return (link_script[:4] == expected[:4] and link_script[4].split() == expected[4].split()
            and link_script[5:] == expected[5:])


def classic_diagnostic_compare(compare_script, filename, stem, tools):
    """Recognize the stock comparison of unfiltered diagnostics and their master."""
    if len(compare_script) != 13 or not compare_script[7].startswith("COMPARESCRIPT="):
        return False
    comparator = compare_script[7].removeprefix("COMPARESCRIPT=")
    perl = PurePosixPath(compare_script[8].split()[0])
    if (not comparator.startswith("/") or not comparator.endswith("/Scripts/utils/errDiff.pl")
            or not perl.is_absolute() or not re.fullmatch(r"perl[0-9.]*", perl.name)):
        return False
    captured = stem + ".err"
    return compare_script == [
        f". ./{stem}.env 2>/dev/null", f"MASTER=./{captured}.master",
        'if (test "$1" != "") then', "FILE=$1", "else", f"FILE={captured}", "fi", f"COMPARESCRIPT={comparator}",
        f"{perl} -w $COMPARESCRIPT {filename} $FILE $MASTER 1> {captured}.res",
        f"if (test $? -ne 0) then {tools}/rm -f {captured}.res ; echo CompareInternalError > {stem}.result ; exit 1 ; fi",
        f"if (test -s {captured}.res) then {tools}/mv -f {captured}.res {stem}.result ; exit 1 ; fi",
        f"{tools}/rm -f {captured}.res", "exit 0",
    ]


def classic_diagnostic_driver(driver, stem, tools, linker):
    """Check Classic's required phase sequence from its saved top-level script."""
    phases = [(f"{stem}.compile.sh $*", "LongCompilation")]
    if linker:
        phases.append((f"{stem}.link.sh $*", "LongLinking"))
    phases.append((f"{stem}.compare-err.sh", "LongCompare"))
    for prefix in ("", "$LIMIT -m$TIME_LIMIT ", "$LIMIT -f$FILESIZE_LIMIT ",
                   "$LIMIT -m$TIME_LIMIT -f$FILESIZE_LIMIT "):
        expected = [f"{tools}/rm -f {stem}.result", f". ./{stem}.env"]
        for filename, stop in phases:
            expected.extend([f"{prefix}./{filename}", "RET=$?"])
            if prefix:
                expected.extend([f"if (test $RET -eq 142) then echo {stop} > {stem}.result ; exit 1 ; fi",
                                 f"if (test $RET -eq 143) then echo LimitInternalError > {stem}.result ; exit 1 ; fi"])
            expected.append("if (test $RET -ne 0) then exit 1 ; fi")
        expected.extend([f"echo SuccessExec > {stem}.result", "exit 0"])
        if driver == expected:
            return True
    return False


def verify_classic_diagnostic(pack, record, filename, stem, diagnostic):
    linker = diagnostic.get("phase") == "link"
    compile_script = stock_commands(pack, record, stem + ".compile.sh", "#       and by: regressionDriver:")
    compare_script = stock_commands(pack, record, stem + ".compare-err.sh", "# generated by: generateCompareScript")
    driver = stock_commands(pack, record, stem + ".sh", "#       and by: generateMetaScript:")
    tools = classic_checked_compile(compile_script, filename, stem, negative=not linker)
    link_script = stock_commands(pack, record, stem + ".link.sh", "#       and by: regressionDriver:") if linker else None
    if (tools is None or record["cores"] or not classic_diagnostic_compare(compare_script, filename, stem, tools)
            or (linker and not classic_negative_link(link_script, stem, tools))
            or not classic_diagnostic_driver(driver, stem, tools, linker)
            or saved_working(pack, record, stem + ".result") != b"DiffCcLdMsg\n"):
        requirement = ("one successful compile and one checked negative link" if linker else "one checked negative compile")
        conflict("classic_promotion_classic_comparator",
                 f"The saved Classic scripts must show {requirement} followed by stock errDiff, with a diagnostic difference result.")


def verify_classic_filtered_compare(pack, record, filename, output, filters):
    """Recognize the ordered stock Classic filter and compare block without running it."""
    stem = output.removesuffix(".out")
    script = saved_working(pack, record, stem + ".compare-out.sh")
    lines = script.decode("utf-8", errors="replace").splitlines() if script is not None else []
    shell = lines[0].removeprefix("#!") if lines and lines[0].startswith("#!") else ""
    body = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    comparators = [line.removeprefix("COMPARESCRIPT=") for line in body if line.startswith("COMPARESCRIPT=")]
    files = [line for line in body if line.startswith("FILE=")]
    masters = [line for line in body if line.startswith("MASTER=")]
    message = ("The saved Classic compare script must verify the ordered filters, original master and stock outDiff comparison.")
    if ("# generated by: generateCompareScript" not in lines or not PurePosixPath(shell).is_absolute()
            or files != ["FILE=$1", "FILE=" + output] or masters != ["MASTER=./" + output + ".master"]
            or len(comparators) != 1 or not comparators[0].startswith("/")
            or not comparators[0].endswith("/Scripts/utils/outDiff.pl")):
        conflict("classic_promotion_classic_comparator", message)
    comparator = comparators[0]
    utils = PurePosixPath(comparator).parent
    commands = [line.split() for line in body]
    invoke = ["$COMPARESCRIPT", filename, "$FILE", "$MASTER", "1>", output + ".res"]
    moves = [(index, args[0]) for index, args in enumerate(commands)
             if PurePosixPath(args[0]).is_absolute() and PurePosixPath(args[0]).name == "mv"
             and args[1:] == ["-f", output, stem + ".raw.out"]]
    if len(moves) != 1:
        conflict("classic_promotion_classic_comparator", message)
    start, move = moves[0]
    end = start + 1 + 2 * len(filters)
    perl = commands[end + 2][:2] if len(commands) > end + 2 else []
    if (len(perl) != 2 or not PurePosixPath(perl[0]).is_absolute()
            or not PurePosixPath(perl[0]).name.startswith("perl") or perl[1] != "-w"):
        conflict("classic_promotion_classic_comparator", message)
    expected = []
    previous = stem + ".raw.out"
    on_failure = ["if", "(test", "$?", "-ne", "0)", "then", "echo", "FilterInternalError",
                  ">", stem + ".result", ";", "exit", "1", ";", "fi"]
    for index, item in enumerate(filters, 1):
        filter_name = PurePosixPath(item["path"]).name
        interpreter = [shell] if filter_name.endswith(".sh") else perl if filter_name.endswith(".pl") else []
        filtered = f"{output}.filt.{index}"
        expected.extend([[*interpreter, str(utils / filter_name), previous, "1>", filtered], on_failure])
        previous = filtered
    expected.extend([[move, "-f", previous, output], ["COMPARESCRIPT=" + comparator], [*perl, *invoke]])
    if commands[start + 1:end + 3] != expected or body.index("FILE=" + output) >= start:
        conflict("classic_promotion_classic_comparator", message)


class ClassicPromotion:
    def __init__(self, reruns, adoption):
        self.reruns = reruns
        self.adoption = adoption

    def records(self):
        try:
            return self.reruns.store.records()
        except (OSError, ValueError) as exc:
            raise APIError(503, "store_read_only", "Restore unavailable native promotion evidence.") from exc

    def preview(self, schedule, case, pack, record, request):
        reviewer, reason = review_text(request)
        unit, change, provenance = self.candidate(schedule, case, pack, record, self.records())
        draft = {"backend": "git", "family": "regression", "unit": unit, "base_revision": self.adoption.head(),
                 "changes": [change]}
        return self.adoption.prepare(draft, promotion={**provenance, "reviewer": reviewer, "reason": reason})

    def candidates(self, schedule, pack, definition):
        runs = {}
        for name, identifier in self.reruns.attempts:
            if name != schedule:
                continue
            try:
                record = manifest_for(pack, identifier, definition)
            except (OSError, ValueError, RecursionError):
                continue
            if record["type"] not in COMPARISON_FAILURES:
                continue
            log, digest = record["log"], record["log_sha256"]
            key = log, digest
            if key not in runs:
                path = PurePosixPath(log)
                label = " · ".join(value for value in (record["view"], PurePosixPath(record["options"]).name,
                                                       "/".join(path.parts[-2:]), digest[:12]) if value)
                runs[key] = {"id": case_id(log, digest, ""), "label": label, "cases": []}
            runs[key]["cases"].append({"id": identifier, "test": record["test"]})
        result = []
        for run in sorted(runs.values(), key=lambda run: run["label"]):
            if len(run["cases"]) >= 2:
                run["cases"].sort(key=lambda item: item["test"])
                result.append(run)
        return {"runs": result}

    def preview_batch(self, schedule, pack, load_case, request):
        reviewer, reason = review_text(request, ("cases",))
        selected = request["cases"]
        if (not isinstance(selected, list) or not 2 <= len(selected) <= 32
                or not all(valid_digest(identifier) for identifier in selected)
                or len(set(selected)) != len(selected)):
            invalid("Select 2–32 distinct saved failures from one Classic run.")
        records = [(identifier, load_case(identifier)) for identifier in selected]
        if len({(record["log"], record["log_sha256"]) for _, record in records}) != 1:
            conflict("classic_promotion_run", "Select failures from the same saved Classic summary.")
        revision = self.adoption.head()
        rows = self.records()
        candidates = []
        for identifier, record in records:
            try:
                _, change, provenance = self.candidate(schedule, identifier, pack, record, rows)
            except APIError as exc:
                raise APIError(exc.status, exc.code, f'{record["test"]}: {exc}') from exc
            candidates.append((change, {**provenance, "master_path": change["path"]}))
        candidates.sort(key=lambda pair: pair[0]["path"])
        changes = [change for change, _ in candidates]
        if len({change["path"].casefold() for change in changes}) != len(changes):
            conflict("classic_promotion_duplicate_master", "Two selected failures target the same master.")
        draft = {"backend": "git", "family": "regression", "unit": "Regression", "base_revision": revision,
                 "changes": changes}
        promotion = {"reviewer": reviewer, "reason": reason, "cases": [item for _, item in candidates]}
        return self.adoption.prepare(draft, promotion=promotion)

    def candidate(self, schedule, case, pack, record, rows):
        native = self.reruns.attempts.get((schedule, case))
        if native is None:
            raise APIError(404, "classic_promotion_unlinked", "Register a corresponding retained native attempt first.")
        store = self.reruns.store
        try:
            attempt, test, entries, baseline = self.reruns.verify(pack, record, native, rows)
            _, suffix = COMPARISON_FAILURES[record["type"]]
            unit, filename = test["id"].rsplit("/", 1)
            stem = PurePosixPath(filename).stem
            source_path = test["sources"][0]["path"]
            master_path = attempt["data"]["native_replay"]["baseline_path"]
            if (not unit.startswith("Regression/") or test["unit"] != unit
                    or source_path != f"groups/{unit}/Src/{filename}"
                    or master_path != f"groups/{unit}/Masters/{stem}.{suffix}"
                    or any(entries[path].link is not None for path in (source_path, master_path))):
                conflict("classic_promotion_master", "Promotion requires a regular per-test Git comparison master in Masters/.")
            if suffix == "err":
                name, candidate, diagnostic = comparison_diagnostic(store, rows, attempt, native, test, entries,
                                                                    baseline, master_path)
                compared, filters = name, []
            else:
                name, compared, candidate, filters = comparison_output(store, rows, attempt, native, test, entries, baseline)
                diagnostic = None
            if saved_working(pack, record, name) != candidate:
                message = ("The saved Classic diagnostic is missing or differs from the native stderr."
                           if diagnostic else "The saved Classic comparison output is missing or differs from the native output.")
                conflict("classic_promotion_actual", message)
            if diagnostic:
                verify_classic_diagnostic(pack, record, filename, stem, diagnostic)
            elif filters:
                verify_classic_filtered_compare(pack, record, filename, name, filters)
            if len(candidate) > MAX_FILE:
                conflict("classic_promotion_size", "The candidate baseline exceeds the Git review size limit.")
        except APIError:
            raise
        except (AttributeError, IndexError, KeyError, OSError, RecursionError, StopIteration, TarError, TypeError, ValueError) as exc:
            raise APIError(409, "classic_promotion_evidence",
                           "Verify the linked failure, source, baseline, and retained native comparison evidence.") from exc

        source = entries[source_path]
        before_sha256 = sha256(baseline)
        provenance = {"schedule": schedule, "case": case, "native_attempt": native, "test": test["id"],
                      "before_sha256": before_sha256, "candidate_sha256": sha256(candidate),
                      "source_path": str(checked_path("cti_" + source_path)),
                      "source_before": {"sha256": sha256(source.data), "mode": 0o755 if source.mode & 0o100 else 0o644}}
        if filters:
            provenance.update(comparison_artifact=compared, filters=filters)
        if diagnostic:
            provenance.update(comparison_artifact=compared, diagnostic=diagnostic)
        change = {"role": "master", "path": "cti_" + master_path, "before_sha256": before_sha256,
                  "mode": 0o755 if entries[master_path].mode & 0o100 else 0o644,
                  "content_base64": base64.b64encode(candidate).decode("ascii")}
        return unit, change, provenance
