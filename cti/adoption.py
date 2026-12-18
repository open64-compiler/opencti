"""Reviewed Git enrollment in transaction-owned staging checkouts."""

import base64
from contextlib import contextmanager
from difflib import unified_diff
import fcntl
from http import HTTPStatus
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess

from .api import APIError, Route, unique_keys
from .records import SHA256, StoreError
from .snapshots import Entry, NAME, archive_entries, pack, read_regular
from .store import atomic_write, canonical, read_file, sha256, sync_dir

SCHEMA = "opencti.git-adoption/v1"
ROUTE = re.compile(r"/v1/adoption-plans/([0-9a-f]{64})/(apply|rollback)")
REVIEW_ROUTE = re.compile(r"/v1/adoption-plans/([0-9a-f]{64})/review")
DRAFT = re.compile(r"[A-Za-z0-9_-]{1,64}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
REV = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
MAX_FILE = 128 * 1024
MAX_PLAN = 2 * 1024 * 1024
FAMILY = {"regression": "Regression", "application": "Applications", "script": "ScriptSuites",
          "benchmark": "Perf", "dsl": "DSL"}
ORDER = {"source": 0, "master": 1, "settings": 2, "parent_enrollment": 3}


def conflict(code, text):
    raise APIError(HTTPStatus.CONFLICT, code, text)


def invalid(text):
    raise APIError(HTTPStatus.BAD_REQUEST, "invalid_adoption", text)


def boundary(name):
    """Interruption point exercised by the adoption recovery check."""


def git(root, *args, allow_missing=False, stdin=None):
    env = {key: val for key, val in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.autocrlf=false",
             "-c", "core.ignorecase=false", "-c", "core.fsmonitor=false", "-C", str(root), *args],
            input=stdin, capture_output=True, timeout=45, check=False, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise APIError(503, "git_unavailable", "Local Git is unavailable") from exc
    if result.returncode and not (allow_missing and result.returncode == 1):
        conflict("git_checkout_unavailable", "Git could not verify the requested checkout or revision")
    return result.stdout


def private_json(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("expected a private JSON file")
    return json.loads(read_regular(path, limit), object_pairs_hook=unique_keys)


def load_config(path, *, offline=False):
    try:
        values = private_json(path, 16 * 1024)
        if set(values) - {"repositories"} != {"checkout", "state", "drafts", "client_token"} or not TOKEN.fullmatch(values["client_token"]):
            raise ValueError
        checkout, state, drafts = (Path(values[name]) for name in ("checkout", "state", "drafts"))
        if any(not path.is_absolute() for path in (checkout, state, drafts)):
            raise ValueError
        service = Adoption(checkout, state, drafts, offline=offline)
        from .repositories import GitRepositories
        service.repositories = GitRepositories(service, values.get("repositories", {}))
        return service, values["client_token"]
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError("Expected private adoption configuration with a Git checkout, external state and drafts, and a client token") from exc


def checked_path(value):
    if (not isinstance(value, str) or not value or len(value) > 200 or
            any(not NAME.fullmatch(part) or part.startswith(".") for part in value.split("/"))):
        invalid("Expected a bounded relative enrollment path")
    return PurePosixPath(value)


def location(root, name):
    path = root
    for part in PurePosixPath(name).parts[:-1]:
        path /= part
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            conflict("path_changed", f"Enrollment directory changed at {name}")
    return root / name


def current(root, name):
    path = location(root, name)
    try:
        data = read_regular(path, MAX_FILE)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise APIError(409, "path_changed", f"Expected a bounded regular file at {name}") from exc
    return {"sha256": sha256(data), "mode": 0o755 if path.stat().st_mode & 0o100 else 0o644}


def git_file(root, revision, name, *, allow_link=False):
    record = git(root, "ls-tree", "-z", revision, "--", name)
    if not record:
        return None, b""
    header, _, entry = record.removesuffix(b"\0").partition(b"\t")
    mode, kind, oid = header.split()
    modes = (b"100644", b"100755", b"120000") if allow_link else (b"100644", b"100755")
    if entry != name.encode() or kind != b"blob" or mode not in modes:
        conflict("path_changed", f"The Git base lacks a regular file at {name}")
    if int(git(root, "cat-file", "-s", oid.decode())) > MAX_FILE:
        invalid(f"The before-image at {name} exceeds the local review limit")
    data = git(root, "cat-file", "blob", oid.decode())
    return {"sha256": sha256(data), "mode": 0o120000 if mode == b"120000" else int(mode[-3:], 8)}, data


def capture_git_inputs(root, revision, names, entries):
    """Use Git blob identities so case pairs survive a case-insensitive checkout."""
    if not REV.fullmatch(revision) or len(names) != len(set(names)):
        invalid("Capture requires a full Git revision and distinct tracked paths")
    output = dict(entries)
    for name in names:
        path = checked_path(name)
        if path.parts[0] != "cti_groups" or len(path.parts) < 2:
            invalid("Select tracked inputs within cti_groups")
        descriptor, data = git_file(root, revision, name, allow_link=True)
        if descriptor is None:
            invalid(f"Missing tracked input: {name}")
        packet_path = "groups/" + name.removeprefix("cti_groups/")
        if packet_path in output:
            invalid(f"Input already exists in the packet: {packet_path}")
        mode = descriptor["mode"]
        output[packet_path] = (Entry(0o777, None, data.decode()) if mode == 0o120000 else Entry(mode, data))
    return archive_entries(pack(output), allow_links=True)


def after(change):
    return {"sha256": change["after_sha256"], "mode": change["mode"]}


def reviewed_changes(root, draft, *, promotion=None):
    if not isinstance(draft, dict) or set(draft) != {"backend", "family", "unit", "base_revision", "changes"}:
        invalid("Drafts require backend, family, unit, base_revision and changes")
    if draft["backend"] == "svn":
        conflict("backend_unavailable", "Live SVN adoption is unavailable")
    if draft["backend"] != "git" or not isinstance(draft["family"], str) or draft["family"] not in FAMILY:
        invalid("Expected Git authority and a supported test family")
    unit = checked_path(draft["unit"])
    batch = promotion is not None and "cases" in promotion
    if (batch and (draft["family"] != "regression" or str(unit) != FAMILY["regression"])
            or not batch and (len(unit.parts) < 2 or unit.parts[0] != FAMILY[draft["family"]])):
        invalid("The unit must be within its Git-owned test family")
    if not isinstance(draft["base_revision"], str) or not REV.fullmatch(draft["base_revision"]):
        invalid("Pin the full reviewed Git revision")
    if not isinstance(draft["changes"], list) or not 1 <= len(draft["changes"]) <= 32:
        invalid("Review 1–32 owned files per transaction")
    base = PurePosixPath("cti_groups") / unit
    masters = {case["master_path"] for case in promotion["cases"]} if batch else None
    if batch and (len(masters) != len(draft["changes"])
                  or masters != {row.get("path") for row in draft["changes"] if isinstance(row, dict)}):
        invalid("Every batch change must match one verified promotion master")
    changes, seen = [], set()
    for row in draft["changes"]:
        if not isinstance(row, dict) or set(row) != {"role", "path", "before_sha256", "mode", "content_base64"}:
            invalid("Each change requires role, path, before_sha256, mode and content_base64")
        dest = checked_path(row["path"])
        role = row["role"]
        allowed = ({"master": str(dest) in masters} if batch else
                   {"source": base / "Src" in dest.parents, "master": base / "Masters" in dest.parents,
                    "settings": dest == base / "tmconfig", "parent_enrollment": dest == base.parent / "tmconfig"})
        if not isinstance(role, str) or not allowed.get(role) or str(dest).casefold() in seen:
            invalid(f"The {role!r} change does not own {dest} or aliases another path")
        seen.add(str(dest).casefold())
        mode = row["mode"]
        if type(mode) is not int or mode not in (0o644, 0o755) or not isinstance(row["content_base64"], str):
            invalid(f"Invalid content or mode at {dest}")
        try:
            raw = base64.b64decode(row["content_base64"], validate=True)
        except ValueError:
            invalid(f"Invalid base64 content at {dest}")
        if len(raw) > MAX_FILE:
            invalid(f"The reviewed content at {dest} exceeds the local limit")
        before, previous = git_file(root, draft["base_revision"], str(dest))
        if (before and before["sha256"]) != row["before_sha256"] or current(root, str(dest)) != before:
            conflict("precondition_changed", f"The reviewed Git base or active contents changed at {dest}")
        new = {"sha256": sha256(raw), "mode": mode}
        if before == new:
            invalid(f"No reviewed change at {dest}")
        try:
            diff = list(unified_diff(previous.decode().splitlines(keepends=True), raw.decode().splitlines(keepends=True),
                                     fromfile="a/" + str(dest) if before else "/dev/null", tofile="b/" + str(dest)))
        except UnicodeError:
            diff = None
        changes.append({"role": role, "path": str(dest), "before": before, "mode": mode, "after_sha256": new["sha256"],
                        "content_base64": base64.b64encode(raw).decode(), "diff": diff})
    return sorted(changes, key=lambda row: (ORDER[row["role"]], row["path"]))


def owned_hashes(plan):
    return [{"path": row["path"], "before": row["before"], "after": after(row)} for row in plan["changes"]]


def promotion_cases(plan):
    promotion = plan.get("promotion")
    return promotion.get("cases", [promotion]) if promotion else ()


def promotion_inputs(case):
    yield "source", case["source_path"], case["source_before"]
    for item in case.get("filters", ()):
        yield "filter", item["path"], {"sha256": item["sha256"], "mode": item["mode"]}


def public_review(plan_id, plan, state):
    changes = [{key: value for key, value in change.items() if key != "content_base64"}
               for change in plan["changes"]]
    return {**plan, "id": plan_id, "changes": changes, "state": state}


def stored(path, expected=None):
    try:
        raw = read_file(path)
        if len(raw) > MAX_PLAN or (expected is not None and sha256(raw) != expected):
            raise ValueError
        return json.loads(raw, object_pairs_hook=unique_keys)
    except (StoreError, ValueError) as exc:
        raise APIError(409, "adoption_metadata_unavailable", f"Cannot verify {path.name}") from exc


class Adoption:
    def __init__(self, checkout, root, drafts, *, offline=False):
        self.checkout = checkout.resolve(strict=not offline)
        self.root = root.resolve()
        self.drafts = drafts.resolve(strict=not offline)
        if (self.root == self.checkout or self.checkout in self.root.parents or self.root in self.checkout.parents
                or self.drafts == self.checkout or self.checkout in self.drafts.parents
                or (not offline and Path(git(self.checkout, "rev-parse", "--show-toplevel").decode().strip()) != self.checkout)):
            raise ValueError("Adoption requires a Git root, with state and drafts outside the checkout")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.stat().st_mode & 0o077:
            raise ValueError("Adoption state must be private")
        for name in ("plans", "journal", "staging", "ready"):
            folder = self.root / name
            folder.mkdir(mode=0o700, exist_ok=True)
            if folder.is_symlink() or folder.stat().st_mode & 0o077:
                raise ValueError("Adoption state must use private directories")

    @contextmanager
    def locked(self):
        with (self.root / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def head(self):
        return git(self.checkout, "rev-parse", "HEAD").decode().strip()

    def regression_units(self):
        """Suggest tracked units from this checkout, preserving Git's case spelling."""
        names = git(self.checkout, "ls-tree", "-d", "-r", "-z", "--name-only", self.head(),
                    "--", "cti_groups/Regression")
        units = set()
        for path in names.decode(errors="replace").split("\0"):
            if not path.endswith("/Src"):
                continue
            unit = path.removeprefix("cti_groups/").removesuffix("/Src")
            if (unit.startswith("Regression/") and len(unit) <= 200 and
                    all(NAME.fullmatch(part) and not part.startswith(".") for part in unit.split("/"))):
                units.add(unit)
        return sorted(units)

    def paths(self, plan_id):
        if not isinstance(plan_id, str) or not SHA256.fullmatch(plan_id):
            invalid("Use the full reviewed plan ID")
        return tuple(self.root / name / (plan_id + suffix)
                     for name, suffix in (("plans", ".json"), ("journal", ".json"), ("staging", ""), ("ready", ".json")))

    def save_journal(self, path, journal):
        raw = canonical(journal)
        atomic_write(path, canonical({"journal": journal, "sha256": sha256(raw)}))

    def journal(self, path, plan_id, plan):
        raw = stored(path)
        journal = raw.get("journal") if isinstance(raw, dict) else None
        if (not isinstance(journal, dict) or raw.get("sha256") != sha256(canonical(journal))
                or set(journal) != {"id", "base_revision", "owned_paths", "state", "completed"}
                or journal["id"] != plan_id or journal["base_revision"] != plan["base_revision"]
                or journal["owned_paths"] != owned_hashes(plan)
                or journal["state"] not in {"prepared", "staging", "ready", "rolling_back", "aborted"}
                or type(journal["completed"]) is not int or not 0 <= journal["completed"] <= len(plan["changes"])
                or journal["state"] == "prepared" and journal["completed"] != 0
                or journal["state"] == "ready" and journal["completed"] != len(plan["changes"])):
            conflict("adoption_metadata_unavailable", "The adoption journal does not match the reviewed plan")
        return journal

    def check_active(self, plan):
        if self.head() != plan["base_revision"]:
            conflict("precondition_changed", "Git HEAD changed after preview. Review a new draft.")
        for change in plan["changes"]:
            if current(self.checkout, change["path"]) != change["before"]:
                conflict("precondition_changed", f"Active checkout changed at {change['path']}")
        for case in promotion_cases(plan):
            for role, path, before in promotion_inputs(case):
                actual, _ = git_file(self.checkout, plan["base_revision"], path)
                if actual != before or current(self.checkout, path) != actual:
                    conflict("precondition_changed", f"Git {role} differs from the captured test at {path}")

    def preview(self, request):
        if set(request) != {"draft"} or not isinstance(request["draft"], str) or not DRAFT.fullmatch(request["draft"]):
            invalid("Select a registered local draft name")
        try:
            draft = private_json(self.drafts / (request["draft"] + ".json"), MAX_PLAN)
        except (OSError, ValueError) as exc:
            raise APIError(400, "invalid_adoption", "The private draft is unavailable") from exc
        return self.prepare(draft)

    def prepare(self, draft, *, promotion=None, enrollment=None):
        """Persist the exact review from a private draft or server-derived promotion."""
        with self.locked():
            if not isinstance(draft, dict):
                invalid("Expected a reviewed draft object")
            if draft.get("base_revision") != self.head():
                conflict("precondition_changed", "The draft is pinned to a different Git HEAD")
            plan = {"schema": SCHEMA, "backend": "git", "family": draft.get("family"), "unit": draft.get("unit"),
                    "base_revision": draft["base_revision"],
                    "changes": reviewed_changes(self.checkout, draft, promotion=promotion)}
            if enrollment is not None:
                plan["enrollment"] = enrollment
            if promotion is not None:
                if any(entry["before"] is None or entry["before"]["mode"] != entry["mode"]
                       for entry in plan["changes"]):
                    conflict("precondition_changed", "The Git master mode differs from the captured master.")
                plan["promotion"] = promotion
                self.check_active(plan)
            encoded = canonical(plan)
            if len(encoded) > MAX_PLAN:
                invalid("The review exceeds the local size limit")
            plan_id = sha256(encoded)
            path, journal_path, staging, ready = self.paths(plan_id)
            if not path.exists():
                if any(candidate.exists() or candidate.is_symlink() for candidate in (path, journal_path, staging, ready)):
                    conflict("adoption_metadata_unavailable", "Existing transaction state lacks the reviewed plan")
                atomic_write(path, encoded)
            if not journal_path.exists():
                if staging.exists() or ready.exists():
                    conflict("adoption_metadata_unavailable", "Existing transaction state lacks the adoption journal")
                self.save_journal(journal_path, {"id": plan_id, "base_revision": plan["base_revision"],
                                                "owned_paths": owned_hashes(plan),
                                                "state": "prepared", "completed": 0})
            stored(path, plan_id)
            journal = self.journal(journal_path, plan_id, plan)
        return public_review(plan_id, plan, journal["state"])

    def review(self, plan_id):
        path, journal_path, staging, ready = self.paths(plan_id)
        with self.locked():
            if not path.exists() and not path.is_symlink():
                raise APIError(404, "adoption_review_missing", "This reviewed plan is not available.")
            plan = stored(path, plan_id)
            journal = self.journal(journal_path, plan_id, plan)
            state = journal["state"]
            if ready.exists() or state == "ready":
                if (stored(ready) != self.reference(plan_id, plan) or journal["completed"] != len(plan["changes"])):
                    conflict("adoption_metadata_unavailable", "Ready reference does not match the reviewed transaction")
                self.check_staging(staging, plan, journal["completed"], recovering=False)
                state = "ready"
            return public_review(plan_id, plan, state)

    def check_staging(self, staging, plan, completed, *, recovering, rolling_back=False):
        if staging.is_symlink() or not staging.is_dir():
            conflict("staging_conflict", "The transaction checkout is unavailable")
        if git(staging, "rev-parse", "HEAD").decode().strip() != plan["base_revision"]:
            conflict("staging_conflict", "The transaction checkout no longer uses the reviewed Git base")
        if git(staging, "diff", "--cached", "--name-only", "-z"):
            conflict("staging_conflict", "An intervening edit changed the staging index")
        changed = set(git(staging, "diff", "--no-ext-diff", "--name-only", "-z").split(b"\0"))
        changed.update(git(staging, "ls-files", "--others", "-z").split(b"\0"))
        owned = {row["path"].encode() for row in plan["changes"]}
        if changed - (owned | {b""}):
            conflict("staging_conflict", "Unowned files changed in the transaction checkout")
        for index, change in enumerate(plan["changes"]):
            actual = current(staging, change["path"])
            required = after(change) if index < completed else change["before"]
            recoverable = recovering and index == completed and actual == after(change)
            reverted = rolling_back and index < completed and actual == change["before"]
            if actual != required and not recoverable and not reverted:
                conflict("staging_conflict", f"Intervening edits changed {change['path']}")

    def reference(self, plan_id, plan):
        return {"id": plan_id, "base_revision": plan["base_revision"], "state": "ready",
                "authority": "git", "unit": plan["unit"]}

    def apply(self, plan_id):
        path, journal_path, staging, ready = self.paths(plan_id)
        with self.locked():
            plan = stored(path, plan_id)
            journal = self.journal(journal_path, plan_id, plan)
            state, completed = journal["state"], journal["completed"]
            reference = self.reference(plan_id, plan)
            if state in {"aborted", "rolling_back"}:
                conflict("adoption_aborted", "This review cannot be applied after rollback began")
            if ready.exists() or state == "ready":
                if (stored(ready) != reference or completed != len(plan["changes"])):
                    conflict("adoption_metadata_unavailable", "Ready reference does not match the reviewed transaction")
                self.check_staging(staging, plan, completed, recovering=False)
                if state != "ready":
                    self.save_journal(journal_path, {**journal, "state": "ready"})
                return reference
            self.check_active(plan)
            if state == "prepared":
                if staging.exists() or staging.is_symlink():
                    conflict("staging_conflict", "The transaction checkout exists before staging was authorized")
                journal["state"] = "staging"
                self.save_journal(journal_path, journal)
            if not staging.exists() and not staging.is_symlink() and completed == 0:
                git(self.root, "clone", "--no-local", "--no-checkout", "--", str(self.checkout), str(staging))
                git(staging, "checkout", "--detach", plan["base_revision"])
                sync_dir(staging.parent)
            self.check_staging(staging, plan, completed, recovering=True)
            boundary("before_first_write")
            for index in range(completed, len(plan["changes"])):
                change = plan["changes"][index]
                name = change["path"]
                if current(staging, name) != after(change):
                    target = location(staging, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    for parent in target.parents:
                        sync_dir(parent)
                        if parent == staging:
                            break
                    atomic_write(target, base64.b64decode(change["content_base64"]), mode=change["mode"])
                boundary("after_" + change["role"])
                journal["completed"] = index + 1
                self.save_journal(journal_path, journal)
            self.check_staging(staging, plan, len(plan["changes"]), recovering=False)
            self.check_active(plan)
            boundary("before_ready")
            atomic_write(ready, canonical(reference))
            boundary("after_ready")
            self.save_journal(journal_path, {**journal, "state": "ready"})
            boundary("before_ack")
            return reference

    def select(self, plan_id):
        """Resolve an explicitly selected, verified generation for discovery."""
        path, journal_path, staging, ready = self.paths(plan_id)
        with self.locked():
            if not ready.exists():
                conflict("generation_unavailable", "The selected Git generation is not ready")
            plan = stored(path, plan_id)
            journal = self.journal(journal_path, plan_id, plan)
            if (journal["state"] not in {"staging", "ready"} or journal["completed"] != len(plan["changes"])
                    or stored(ready) != self.reference(plan_id, plan)):
                conflict("adoption_metadata_unavailable", "The selected ready generation cannot be verified")
            self.check_staging(staging, plan, journal["completed"], recovering=False)
            return staging

    def overlay(self, plan_id, entries):
        """Pin exact reviewed changes over a packet matching the Git before-images."""
        stage = self.select(plan_id)
        path, _, _, _ = self.paths(plan_id)
        plan = stored(path, plan_id)
        for case in promotion_cases(plan):
            for role, path, before in promotion_inputs(case):
                name = "groups/" + path.removeprefix("cti_groups/")
                entry = entries.get(name)
                if (entry is None or entry.data is None or entry.link is not None
                        or {"sha256": sha256(entry.data), "mode": 0o755 if entry.mode & 0o100 else 0o644} != before):
                    conflict("precondition_changed", f"The packet {role} differs from the captured test at {name}")
        output = dict(entries)
        for change in plan["changes"]:
            name = change["path"]
            packet_path = "groups/" + name.removeprefix("cti_groups/")
            old = entries.get(packet_path)
            before = {"sha256": sha256(old.data), "mode": old.mode} if old and old.data is not None else None
            if before != change["before"] or (old is not None and old.data is None):
                conflict("precondition_changed", f"The packet does not contain the reviewed before-image of {packet_path}")
            raw = read_regular(location(stage, name), MAX_FILE)
            if sha256(raw) != change["after_sha256"]:
                conflict("staging_conflict", f"The selected generation changed at {name}")
            output[packet_path] = Entry(change["mode"], raw)
        return output

    def check_promotion_comparisons(self, plan_id, tests):
        """Keep the reviewed comparison for affected tests selected in a new plan."""
        plan = stored(self.paths(plan_id)[0], plan_id)
        enrollment = plan.get("enrollment", {})
        if expected := enrollment.get("diagnostic"):
            selected = next((row for row in tests if row["id"] == enrollment["test"]), None)
            if selected:
                diagnostic = selected.get("regression_extension", {}).get("diagnostic", {})
                if (diagnostic.get("phase", "compile") != expected["phase"]
                        or diagnostic.get("baseline") != expected["baseline"]):
                    conflict("precondition_changed", "Register the reviewed compile diagnostic in regression-suite.json.")
        reviewed = {case["test"]: case for case in promotion_cases(plan)}
        for test in tests:
            name = test["id"]
            case = reviewed.get(name, {})
            extension = test.get("regression_extension", {})
            if filters := case.get("filters"):
                required = [PurePosixPath(item["path"]).name for item in filters]
                if extension.get("output_filters") != required:
                    conflict("precondition_changed", f"The ordered output filters differ from the reviewed comparison for {name}")
            if diagnostic := case.get("diagnostic"):
                source = "groups/" + case["source_path"].removeprefix("cti_groups/")
                if (extension.get("diagnostic") != diagnostic
                        or set(extension) - {"diagnostic", "allow_overrides", "tools"}
                        or test.get("driver", "regression") != "regression"
                        or [entry["path"] for entry in test["sources"]] != [source]
                        or test.get("auxiliary")):
                    conflict("precondition_changed", f"The qualified diagnostic comparison differs from the reviewed master for {name}")
        return enrollment

    def rollback(self, plan_id):
        """Withdraw readiness and keep published generation bytes for existing readers."""
        path, journal_path, staging, ready = self.paths(plan_id)
        with self.locked():
            plan = stored(path, plan_id)
            journal = self.journal(journal_path, plan_id, plan)
            if journal["state"] == "aborted":
                return {"id": plan_id, "state": "aborted"}
            if staging.exists() or staging.is_symlink():
                self.check_staging(staging, plan, journal["completed"], recovering=not ready.exists(),
                                   rolling_back=journal["state"] == "rolling_back")
            if ready.exists():
                if stored(ready) != self.reference(plan_id, plan):
                    conflict("adoption_metadata_unavailable", "The ready reference changed")
                if journal["state"] != "ready":
                    journal["state"] = "ready"
                    self.save_journal(journal_path, journal)
                ready.unlink()
                sync_dir(ready.parent)
            elif staging.exists() and journal["state"] != "ready":
                # An unpublished checkout can be reversed only if every owned path
                # still matches the verified transaction. Preserve unrelated paths.
                if journal["state"] != "rolling_back":
                    journal["state"] = "rolling_back"
                    self.save_journal(journal_path, journal)
                for change in reversed(plan["changes"]):
                    name = change["path"]
                    if current(staging, name) != after(change):
                        continue
                    target = location(staging, name)
                    if change["before"] is None:
                        target.unlink()
                        sync_dir(target.parent)
                    else:
                        _, raw = git_file(staging, plan["base_revision"], name)
                        atomic_write(target, raw, mode=change["before"]["mode"])
            self.save_journal(journal_path, {**journal, "state": "aborted"})
            return {"id": plan_id, "state": "aborted"}

    def resolve(self, path):
        if path == "/v1/adoption-plans":
            return Route(write=self.preview, json_body=True)
        review = REVIEW_ROUTE.fullmatch(path)
        if review:
            return Route(write=lambda: self.review(review[1]))
        matched = ROUTE.fullmatch(path)
        if matched:
            plan_id, action = matched.groups()
            operation = self.apply if action == "apply" else self.rollback
            return Route(write=lambda: operation(plan_id))
        return None


def svn_boundary(authority, operation, recorded=None):
    if authority == "git":
        conflict("git_authority", "Legacy SVN enrollment writers are disabled for this Git-owned scope")
    if authority == "svn" and operation == "inspect_recorded" and isinstance(recorded, dict):
        if (set(recorded) == {"uuid", "revision", "url", "properties", "externals", "empty_directories"} and
                type(recorded["revision"]) is int and isinstance(recorded["url"], str)
                and isinstance(recorded["properties"], dict) and isinstance(recorded["externals"], list)
                and isinstance(recorded["uuid"], str) and isinstance(recorded["empty_directories"], list)):
            return recorded
    conflict("backend_unavailable", "Live SVN retrieval and publication are unavailable")
