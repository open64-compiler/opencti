"""Run a native attempt's saved recipes once in an ephemeral private session."""

from http import HTTPStatus
import os
import selectors
import subprocess
import time

from tools.cti_session.capture import SessionError

from .api import APIError
from .ingest import BINARY_LIMIT
from .store import decode, sha256

OUTPUT_LIMIT = 16 * 1024


def _observed_phases(recipe, report):
    """Only replay complete scripts through the original failing step."""
    observed = report["phases"]
    phases = recipe["phases"][:len(observed)]
    if (not isinstance(observed, list) or not observed or len(observed) != len(phases)
            or [item["disposition"] for item in observed] != ["continue"] * (len(phases) - 1) + ["failed"]):
        raise ValueError("The original failing step could not be verified. Use Terminal for manual replay.")
    for phase, item in zip(phases, observed):
        name, mode, steps = phase["name"], phase["mode"], item["steps"]
        if not steps or item["phase"] != name or [s["argv"] for s in steps] != phase["argv"]:
            raise ValueError(f"Use Terminal for {name}. The original execution did not cover the complete saved script.")
        if mode not in {"checked", "marker", "compare", "exit_compare", "filtered_compare", "diagnostic_baseline", "unchecked"}:
            raise ValueError(f"Use Terminal for {name}. A script exit cannot verify the {mode} expectation.")
        if (item.get("process_signal_name") or item.get("diagnostic_signal")
                or any(s.get("signal") or s.get("timed_out") or s.get("launch_error")
                       or type(s.get("returncode")) is not int or s["returncode"] < 0 for s in steps)):
            raise ValueError(f"Use Terminal for {name}. A script exit cannot verify the original signal, timeout or launch error.")
        if mode == "unchecked" and (item["disposition"] != "continue" or any(s["returncode"] for s in steps)):
            raise ValueError(f"Use Terminal for {name}. The harness did not check this exit status.")
    return phases


def _inputs(catalog, identifier):
    attempt = catalog.lookup("attempt", identifier)
    if attempt.get("status") != "failed":
        raise ValueError("Choose a failed attempt to replay.")
    if catalog.unavailable_objects:
        raise ValueError("Restore unavailable evidence before replaying.")
    source = catalog.portable.get(identifier)
    if not source or "files" not in source[1]:
        raise ValueError("Automatic replay requires a verified native capture with staged inputs.")
    if catalog.replay.session_state is None:
        raise ValueError("Enable local Docker sessions to replay this failure.")
    plan = source[1]
    artifacts = {item["path"]: item["sha256"] for item in catalog.manifests[identifier]["entries"]
                 if item["sha256"]}
    if "recipe.json" not in artifacts or "observation.json" not in artifacts:
        raise ValueError("The original native recipe or observation is missing.")
    recipe = decode(catalog.store.read_object(artifacts["recipe.json"], max_bytes=BINARY_LIMIT))
    report = decode(catalog.store.read_object(artifacts["observation.json"], max_bytes=BINARY_LIMIT))
    if (any(recipe[key] != plan[key] for key in ("unit", "stem", "files"))
            or report["recipe_sha256"] != artifacts["recipe.json"] or report["archive_sha256"] != source[2]["results.tar"]
            or report["verdict"] != "failed" or report["tag"] != attempt.get("raw_tag")):
        raise ValueError("The saved recipe is incomplete or does not match this attempt.")
    recipe["phases"] = _observed_phases(recipe, report)
    stem = plan["stem"]
    scripts = [f"{stem}.{step.get('suffix', step['name'])}.sh" for step in recipe["phases"]]
    required = [stem + ".env", *scripts]
    staged = {destination for _, destination in recipe["files"]}
    if staged.intersection([*required, "opencti-replay.env"]):
        raise ValueError("A staged input conflicts with a saved script or environment file.")
    for name in required:
        if name not in artifacts:
            raise ValueError(f"Missing saved replay file: {name}")
    return source, {name: artifacts[name] for name in required}, scripts, artifacts, recipe


def replay_problem(catalog, identifier):
    """Lightweight read-only eligibility check. Docker is contacted only on POST."""
    try:
        _inputs(catalog, identifier)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return str(exc) or "The retained recipe is unavailable."
    return None


def _capture(argv, timeout):
    """Drain combined streams, keeping only the tail even for noisy tools."""
    deadline = time.monotonic() + timeout
    output = bytearray()
    truncated = False
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise subprocess.TimeoutExpired(argv, timeout)
                    chunk = os.read(child.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > OUTPUT_LIMIT:
                        truncated = True
                        del output[:-OUTPUT_LIMIT]
            code = child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            code = 124
        finally:
            if child.poll() is None:
                child.kill()
    return code, bytes(output), truncated


# Read only an immediate, single-link regular file in this private container.
# Never export the work tree or follow a test's links for a short diagnostic.
_READ_DIAGNOSTIC = """
import os, stat, sys
with os.fdopen(os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as f:
    info = os.fstat(f.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        sys.exit(1)
    limit = int(sys.argv[2]) + 1
    f.seek(max(0, info.st_size - limit))
    sys.stdout.buffer.write(f.read(limit))
"""


def _diagnostic(recipe, phase):
    stem = recipe["stem"]
    if phase == "run" and recipe.get("application"):
        return "compare.results"
    if phase in ("compile", "link") and any(step["name"] == phase and step["mode"] == "diagnostic_baseline"
                                             for step in recipe["phases"]):
        return stem + ".err"
    output = next((step.get("output") for step in recipe["phases"] if step["name"] == "run"), None)
    if output and "/" not in output and phase in ("compare", "run"):
        return output + (".diff" if phase == "compare" else "")
    return None


def _inspect_failure(recipe, artifacts, name, container, cwd, output, truncated):
    path = _diagnostic(recipe, name)
    if path:
        status, data, cut = _capture([
            "docker", "exec", "--workdir", cwd, container, "/usr/bin/python3", "-I",
            "-c", _READ_DIAGNOSTIC, path, str(OUTPUT_LIMIT)], 10)
        if status or not data:
            return output, truncated, None
        output += b"\n" + path.encode() + b"\n" + data
        truncated = truncated or cut or len(output) > OUTPUT_LIMIT
        digest = artifacts.get(path) if not cut else None
    elif name in ("compile", "link") and output and not truncated:
        data = output
        digest = artifacts.get(recipe["stem"] + ".err")
    else:
        return output, truncated, None
    return output, truncated, sha256(data) == digest if digest else None


def _run(engine, receipt, commands, recipe, artifacts):
    results = []
    outcome, failed, match = "passed", None, None
    for step, (group, script) in zip(recipe["phases"], commands):
        name = step["name"]
        with engine.phase_command(receipt["session_id"], group, script=script) as (argv, timeout, container):
            code, output, truncated = _capture(argv, timeout)
            if code == 124:
                outcome = "timeout"
            elif code < 0 or code >= 125 or code == 70 or (code and output.startswith(b"CTI session:")):
                outcome = "error"
            elif code and step["mode"] == "unchecked":
                outcome = "error"
                output += b"\nThe harness did not check this exit status. Use Terminal to continue replay manually."
                truncated = truncated or len(output) > OUTPUT_LIMIT
            elif code:
                outcome = "failed"
                output, truncated, match = _inspect_failure(
                    recipe, artifacts, name, container, receipt["cwd"], output, truncated)
                if name != recipe["phases"][-1]["name"]:
                    # An earlier script's output is not the saved failure diagnostic.
                    match = None
            results.append({"name": name, "exit_code": code, "truncated": truncated,
                            "output": output[-OUTPUT_LIMIT:].decode("utf-8", "replace")})
            if code:
                failed = name
                break
    return {"session_id": receipt["session_id"], "outcome": outcome, "failure_phase": failed,
            "diagnostic_match": match, "phases": results}


def fresh_replay(catalog, identifier):
    """Execute only the saved phase sequence. No session record or attempt is written."""
    try:
        source, fresh_files, scripts, artifacts, recipe = _inputs(catalog, identifier)
        spec, data = catalog.replay.bundle(identifier, source, fresh_files=fresh_files)
        commands = [(name, script) for name, group in spec["phases"].items() for script in group]
        if [script for _, script in commands] != scripts:
            raise ValueError("The saved scripts do not match the original phase sequence.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise APIError(HTTPStatus.CONFLICT, "replay_unavailable", str(exc)) from exc
    engine, receipt = catalog.replay.prepare_session(data)
    session = receipt["session_id"]
    try:
        result = _run(engine, receipt, commands, recipe, artifacts)
    except (OSError, ValueError, SessionError, KeyError, subprocess.SubprocessError) as exc:
        raise APIError(HTTPStatus.CONFLICT, "replay_error", str(exc)) from exc
    finally:
        try:
            engine.remove(session, quiet=True)
        except (OSError, ValueError, SessionError, KeyError, subprocess.SubprocessError) as exc:
            raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "replay_cleanup",
                           f"Could not remove private replay session {session}. Check the local Docker engine.") from exc
    return {**result, "cleaned_up": True}
