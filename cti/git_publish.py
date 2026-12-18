"""Preview a reviewed generation, then explicitly publish it to a new origin branch."""

import argparse
import base64
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .adoption import SCHEMA, after, git, git_file, load_config, reviewed_changes, stored
from .records import StoreError
from .store import canonical, sha256


def origin(checkout):
    """Use one explicit destination. Never accept a remote from a browser or a draft."""
    fetch = git(checkout, "remote", "get-url", "--all", "origin").decode().splitlines()
    push = git(checkout, "remote", "get-url", "--push", "--all", "origin").decode().splitlines()
    if len(fetch) != 1 or fetch != push or not fetch[0].isprintable():
        raise ValueError("Configure a single matching fetch and push URL for origin")
    url = fetch[0]
    if Path(url).is_absolute():
        return str(Path(url).resolve(strict=True))
    if "://" not in url and re.fullmatch(r"(?:[a-zA-Z0-9_.-]+@)?[a-zA-Z0-9][a-zA-Z0-9_.-]*:[a-zA-Z0-9_/.-]+", url):
        return url  # SSH scp syntax
    parsed = urlsplit(url)
    if (parsed.scheme not in ("https", "ssh") or not parsed.hostname or parsed.password is not None
            or parsed.scheme == "https" and parsed.username or parsed.query or parsed.fragment):
        raise ValueError("Use a credential-free HTTPS or SSH origin, or an absolute local Git path")
    return url


def verify(service, plan):
    """Recheck ownership, modes and the before/after images against the reviewed base."""
    if plan["schema"] != SCHEMA:
        raise ValueError("Expected a Git adoption generation")
    draft = {key: plan[key] for key in ("backend", "family", "unit", "base_revision")}
    draft["changes"] = []
    for change in plan["changes"]:
        if not change["path"].startswith("cti_groups/"):
            raise ValueError("Only reviewed test files can be published")
        row = {key: change[key] for key in ("path", "role", "mode", "content_base64")}
        row["before_sha256"] = change["before"] and change["before"]["sha256"]
        draft["changes"].append(row)
    if reviewed_changes(service.checkout, draft, promotion=plan.get("promotion")) != plan["changes"]:
        raise ValueError("The published changes must match the original review")
    service.check_active(plan)


def push_review(service, plan, info):
    # Work on a disposable index and object store. Never stage local edits,
    # transform reviewed bytes through clean filters, or touch the original refs.
    with TemporaryDirectory(prefix="opencti-publication-") as directory:
        repo = Path(directory).resolve()
        git(repo, "clone", "--bare", "--shared", "--no-tags", "--", str(service.checkout), ".")
        dest, base = info["origin"], info["base_revision"]
        ref = "refs/heads/" + info["branch"]
        refs = git(repo, "ls-remote", "--heads", "--", dest).splitlines()
        heads = {name: oid for oid, name in (line.split(b"\t") for line in refs)}
        if ref.encode() in heads:
            raise ValueError("The review branch already exists. Inspect it before retrying.")
        if base.encode() not in heads.values():
            raise ValueError("Review against a current origin branch tip to avoid publishing unrelated history")

        git(repo, "read-tree", base)
        for change in plan["changes"]:
            data = base64.b64decode(change["content_base64"], validate=True)
            blob = git(repo, "hash-object", "-w", "--stdin", "--no-filters", stdin=data).decode().strip()
            git(repo, "update-index", "--add", "--cacheinfo", f"100{change['mode']:o}", blob, change["path"])
        tree = git(repo, "write-tree").decode().strip()
        commit = git(repo, "-c", "user.name=OpenCTI", "-c", "user.email=opencti@localhost",
                     "commit-tree", tree, "-p", base, "-m",
                     f"Review {plan['unit']} changes\n\nOpenCTI generation {info['generation']}").decode().strip()
        changed = git(repo, "diff-tree", "--no-commit-id", "-r", "--name-only", "--no-renames", "-z", base, commit)
        if (set(changed.split(b"\0")[:-1]) != {row["path"].encode() for row in plan["changes"]}
                or any(git_file(repo, commit, row["path"])[0] != after(row) for row in plan["changes"])):
            raise ValueError("Git produced changes outside the review")
        # Empty expected value makes this an atomic create-only ref update, even
        # if another publisher won the race after ls-remote.
        git(repo, "push", "--no-follow-tags", "--recurse-submodules=no", f"--force-with-lease={ref}:",
            "--", dest, f"{commit}:{ref}")
        return commit


def publish(service, generation, approve=None):
    service.select(generation)
    plan_path, _, _, ready = service.paths(generation)
    # Keep withdrawal serialized with publication. The commit reads only the
    # hash-checked plan, even if a local editor changes staging after selection.
    with service.locked():
        plan = stored(plan_path, generation)
        if stored(ready) != service.reference(generation, plan):
            raise ValueError("The Git generation is no longer ready")
        verify(service, plan)
        info = {"generation": generation, "base_revision": plan["base_revision"],
                "branch": "opencti/review-" + generation, "origin": origin(service.checkout),
                "changes": [{"path": row["path"], **after(row)} for row in plan["changes"]]}
        approval = sha256(canonical(info))
        if approve is None:
            return {**info, "status": "preview", "approval": approval}
        if approve != approval:
            raise ValueError("Preview the current generation and origin before approving publication")
        return {**info, "status": "published", "commit": push_review(service, plan, info)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adoption-config", type=Path, required=True)
    parser.add_argument("--generation", required=True, help="ready Git adoption review ID")
    parser.add_argument("--approve", help="publish only with the approval digest printed by the preview")
    args = parser.parse_args()
    try:
        service, _ = load_config(args.adoption_config)
        print(json.dumps(publish(service, args.generation, args.approve), indent=2))
    except (OSError, ValueError, StoreError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
