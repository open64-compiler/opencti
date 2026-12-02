"""Check the pinned FT18 image and replay the retained FT03 failure offline."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.cti_session.capture import SessionError, digest
from tools.cti_session.cli import Docker

EVIDENCE = ROOT / "validation/phase0/legacy/evidence/ft18-001"
SPEC = EVIDENCE / "portable-kit/session.json"
CLI = ROOT / "tools/cti-session"
PHASES = {"compile": 0, "link": 0, "run": 0, "compare-out": 1}
MARKER = "FT18_RESULT "
REPLAY = """\
set -eu
printf 'FT18_RESULT cwd %s\n' "$PWD"
printf 'FT18_RESULT environment %s %s\n' "$CC" "$OPT_LEVEL"
for phase in compile link run compare-out; do
  result=0
  bash "./output_mismatch.$phase.sh" || result=$?
  printf 'FT18_RESULT phase %s %s\n' "$phase" "$result"
done
printf 'FT18_RESULT actual '; cat output_mismatch.out
printf 'FT18_RESULT expected '; cat output_mismatch.out.master
printf 'private workspace check\n' > ft18-phase1-note.txt
if (printf 'unexpected baseline write\n' >> output_mismatch.out.master) 2>/dev/null; then
  printf 'FT18_RESULT baseline writable\n'
else
  printf 'FT18_RESULT baseline read-only\n'
fi
"""


def capsule():
    sums = json.loads((EVIDENCE / "SHA256SUMS.json").read_text())
    if digest(SPEC) != sums["portable-kit/session.json"]:
        raise ValueError("FT18 portable specification digest does not match the retained manifest")
    return json.loads(SPEC.read_text())


def preflight(spec, archive, docker):
    image = spec["image"]
    reasons = []
    engine = docker.call("version", "--format", "{{json .Server}}")
    host = json.loads(engine.stdout)
    arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(host["Arch"], host["Arch"])
    platform = f"{host['Os']}/{arch}"
    if platform != spec["platform"]:
        reasons.append(f"Docker engine is {platform}; FT18 requires {spec['platform']}")
    installed = docker.inspect("image", image["id"])
    cached = installed is not None and (
        installed["Id"] == image["id"]
        and installed["Os"] + "/" + installed["Architecture"] == spec["platform"]
    )
    verified = False
    if archive is not None:
        verified = archive.is_file() and archive.stat().st_size == image["archive_bytes"]
        verified = verified and digest(archive) == image["archive_sha256"]
        if not verified:
            reasons.append("The supplied archive does not match the retained size and SHA-256")
    elif not cached:
        reasons.append("The pinned image is missing from this Docker engine and no retained archive was supplied")
    return {
        "status": "blocked" if reasons else "ready",
        "docker_platform": platform,
        "required_platform": spec["platform"],
        "image_id": image["id"],
        "image_cached": cached,
        "archive_bytes": image["archive_bytes"],
        "archive_sha256": image["archive_sha256"],
        "archive_verified": verified,
        "reasons": reasons,
    }


def replay(output, archive):
    session_cli = [sys.executable, "-B", str(CLI), "--state-dir", str(output / "sessions")]
    args = ["open", "--spec", str(SPEC), "--no-attach", "--json"]
    if archive is not None:
        args += ["--image-archive", str(archive)]
    opened = subprocess.run(session_cli + args, capture_output=True, text=True, timeout=660)
    (output / "session.stdout").write_text(opened.stdout)
    (output / "session.stderr").write_text(opened.stderr)
    if opened.returncode:
        raise ValueError("The preserved session could not open. See session.stderr.")
    receipt = json.loads(opened.stdout)
    session_id = receipt["session_id"]
    try:
        if receipt["cwd"] != "/capture/original/work/Regression/FT03" or not receipt["readiness"]["replay_ready"]:
            raise ValueError("The session did not open on the preserved replay-ready attempt")
        result = subprocess.run(
            session_cli + ["exec", session_id, "--", "bash", "-c", REPLAY],
            capture_output=True, text=True, timeout=180,
        )
        (output / "replay.stdout").write_text(result.stdout)
        (output / "replay.stderr").write_text(result.stderr)
        expected = [
            "cwd /capture/original/work/Regression/FT03", "environment /usr/bin/gcc 0",
            *(f"phase {phase} {code}" for phase, code in PHASES.items()),
            "actual actual", "expected expected", "baseline read-only",
        ]
        observed = [line[len(MARKER):] for line in result.stdout.splitlines() if line.startswith(MARKER)]
        if result.returncode or observed != expected:
            raise ValueError("Saved phase results differ from the retained FT18 oracle. See replay.stdout.")
    finally:
        removed = subprocess.run(session_cli + ["remove", session_id], capture_output=True, text=True, timeout=90)
        (output / "cleanup.stdout").write_text(removed.stdout)
        (output / "cleanup.stderr").write_text(removed.stderr)
        if removed.returncode:
            raise ValueError("Private replay session cleanup failed. See cleanup.stderr.")
    return {"attempt": "capture:Regression/FT03/output_mismatch", "phases": PHASES,
            "actual": "actual", "expected": "expected", "baseline_read_only": True,
            "private_session_removed": True, "original_mismatch_preserved": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-archive", type=Path, help="original retained runtime-image.tar")
    parser.add_argument("--output", type=Path, help="new private output directory outside the checkout")
    args = parser.parse_args()
    try:
        archive = args.image_archive.resolve() if args.image_archive else None
        report = preflight(capsule(), archive, Docker())
        print(json.dumps(report, indent=2), flush=True)
        if report["status"] != "ready":
            return 2
        if args.output:
            output = args.output.resolve()
            if output == ROOT or ROOT in output.parents:
                raise ValueError("replay output must be outside the source checkout")
            output.mkdir(mode=0o700)
            observed = replay(output, archive)
            (output / "summary.json").write_text(json.dumps({
                "status": "pass_for_ft18_standalone_replay", "runtime": report, **observed,
            }, indent=2) + "\n")
            print("Replay passed. Evidence:", output / "summary.json")
    except (OSError, ValueError, SessionError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"FT18 replay: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
