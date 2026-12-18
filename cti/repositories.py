"""Git source selection shared by CTI families. No worker or test code runs during enrollment."""

import argparse
import json
from pathlib import Path, PurePosixPath
import re

from .adoption import DRAFT, FAMILY, REV, checked_path, conflict, git, invalid, load_config, private_json
from .api import APIError, Route
from .records import SHA256, StoreError
from .snapshots import Entry, archive_entries, link_destination, pack
from .store import atomic_write, canonical, read_file, sha256

MAX_SOURCE = 128 * 1024 * 1024
MAX_PATHS = 25000
LIMIT = 2 * 1024 * 1024
PREFIX = "cti_groups/"
REF = re.compile(r"refs/(heads|tags|remotes)/[a-zA-Z0-9_./+-]{1,200}")


def tree(root, commit, path, recursive=False):
    args = ["--literal-pathspecs", "ls-tree", "-lz"]
    if recursive:
        args.append("-r")
    if not recursive and path:
        path += "/"
    raw = git(root, *args, commit, "--", *([path] if path else []))
    records = {}
    for line in raw.split(b"\0"):
        if line:
            head, name = line.split(b"\t", 1)
            mode, kind, oid, size = head.decode().split()
            records[name.decode()] = (mode, kind, oid, int(size) if size != "-" else 0)
    return records


def blobs(root, records):
    """Read immutable Git objects without filters, checkout or platform case folding."""
    if not records or len(records) > MAX_PATHS or sum(row[3] for row in records.values()) > MAX_SOURCE:
        invalid("Select a nonempty subtree of at most 25,000 files and 128 MiB.")
    if any(row[0] not in ("100644", "100755", "120000") for row in records.values()):
        invalid("Pin submodules separately before enrolling this tree.")
    raw = git(root, "cat-file", "--batch", stdin="".join(row[2] + "\n" for row in records.values()).encode())
    offset = 0
    files = {}
    for path, (mode, _, oid, size) in records.items():
        header = f"{oid} blob {size}\n".encode()
        if not raw.startswith(header, offset):
            invalid("Git did not return the selected blob.")
        offset += len(header)
        data = raw[offset:offset + size]
        offset += size + 1
        files[path] = Entry(0o777, None, data.decode()) if mode == "120000" else Entry(int(mode[-3:], 8), data)
    if offset != len(raw):
        invalid("Git returned an incomplete tree.")
    return files


def source_files(root, revision, path, destination, directory_links):
    """Use existing CTI units, a native DSL packet, or map one external tree into a unit."""
    if destination:
        unit = checked_path(destination)
        if len(unit.parts) < 2 or unit.parts[0] not in FAMILY.values() or unit.parts[0] == "DSL":
            invalid("Use a unit under Regression, Applications, ScriptSuites or Perf.")
        source = blobs(root, tree(root, revision, path, True))
        files = {}
        for name, entry in source.items():
            relative = PurePosixPath(name).relative_to(path) if path and name != path else PurePosixPath(name).name if path else name
            files[f"groups/{unit}/Src/{relative}"] = entry
        driver = {"Regression": "regression.pl", "ScriptSuites": "script-driver.pl"}.get(unit.parts[0], "application.pl")
        config = f"UNIT_DRIVER={driver}\n"
        for wrapper in ("Makefile.CTI", "Makefile.perf"):
            if driver == "application.pl" and f"groups/{unit}/Src/{wrapper}" in files:
                config += f"MAKEWRAPPER={wrapper}\n"
                break
        files[f"groups/{unit}/tmconfig"] = Entry(0o644, config.encode())
        return files
    if path != "cti_groups" and not path.startswith(PREFIX):
        # An existing DSL packet carries its own manifest and layout.
        prefix = path + "/" if path else ""
        if prefix + "dsl.json" not in tree(root, revision, path):
            invalid("Select a CTI group or enter a destination unit for external sources.")
        source = blobs(root, tree(root, revision, path, True))
        return {name.removeprefix(prefix): entry for name, entry in source.items()}
    subtree = path.partition("/Src/")[0].removesuffix("/Src")
    records = tree(root, revision, subtree, True)
    for parent in PurePosixPath(subtree).parents:
        if parent != PurePosixPath("."):
            records.update(tree(root, revision, str(parent / "tmconfig"), True))
    files = {"groups/" + name.removeprefix(PREFIX): entry for name, entry in blobs(root, records).items()}
    # Classic wrappers such as Perf/ex1 link a directory of shared utilities.
    # Expand from the same commit, never by following a host filesystem link.
    for name, entry in list(files.items()):
        if entry.link is None:
            continue
        target = link_destination(name, entry.link)
        if target in files:
            continue
        if not target.startswith("groups/"):
            invalid("Support directories must stay within the suite.")
        src = PREFIX + target.removeprefix("groups/")
        deps = tree(root, revision, src, True)
        if not deps:
            invalid(f"Missing Git dependency for {name}")
        if src in deps:
            files[target] = blobs(root, deps)[src]
            continue
        if (len(files) + len(deps) > MAX_PATHS or
                sum(len(item.data or b"") for item in files.values()) + sum(v[3] for v in deps.values()) > MAX_SOURCE):
            invalid("The linked tree exceeds the source snapshot limit.")
        directory_links[name] = entry.link
        del files[name]
        for dependency, blob in blobs(root, deps).items():
            files[name + dependency[len(src):]] = blob
    return files


def discover(files):
    from .test_launcher import tracked_tests
    from .adapters import native_dsl
    if "dsl.json" in files:
        cases = native_dsl.resolve(archive_entries(pack(files), allow_links=True))["tests"]
        return {case["id"]: case["unit"] for case in cases}
    def content(name):
        key = "groups/" + name
        entry = files[key]
        if entry.link:
            return files[link_destination(key, entry.link)].data
        return entry.data

    names = {name.removeprefix("groups/") for name in files if name.startswith("groups/")}
    for path in names:
        if path.startswith("Regression/") and path.endswith("/tmconfig.list"):
            aliases = set()
            for line in content(path).decode().splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                alias, sep, sources = line.partition(":")
                alias = alias.strip()
                if (not sep or not re.fullmatch(r"[A-Za-z0-9_+.-]+", alias) or alias in (".", "..")
                        or not sources.split() or alias in aliases or path[:-len("tmconfig.list")] + "Src/" + alias in names):
                    invalid(f"Ambiguous or invalid test alias in {path}.")
                aliases.add(alias)
    return tracked_tests(names, content)


def verify_paths(files):
    if len(files) > MAX_PATHS or sum(len(entry.data or b"") for entry in files.values()) > MAX_SOURCE:
        invalid("The linked tree exceeds the source snapshot limit.")
    for name, entry in files.items():
        checked_path(name)
        if entry.link is not None:
            target = files.get(link_destination(name, entry.link))
            if target is None or target.data is None:
                invalid(f"Include the regular dependency for {name} in the selected tree.")


def path_is_peer_source(name):
    from .test_launcher import SUFFIXES
    return "/" not in name and PurePosixPath(name).suffix in SUFFIXES


class GitRepositories:
    """One operator allowlist. The browser only supplies aliases, refs and relative paths."""

    def __init__(self, adoption, registrations):
        self.adoption = adoption
        self.roots = {"default": adoption.checkout}
        self.fetchable = set()
        if not isinstance(registrations, dict):
            raise ValueError("Expected a map of registered repositories")
        for alias, item in registrations.items():
            if (not DRAFT.fullmatch(alias) or alias == "default" or not isinstance(item, dict)
                    or set(item) - {"checkout", "fetch"} or not isinstance(item.get("checkout"), str)
                    or type(item.get("fetch", False)) is not bool):
                raise ValueError("Invalid registered repository")
            root = Path(item["checkout"])
            if not root.is_absolute() or root == adoption.root or adoption.root in root.parents or root in adoption.root.parents:
                raise ValueError("Use a dedicated Git checkout outside enrollment state")
            self.roots[alias] = root
            if item.get("fetch"):
                self.fetchable.add(alias)
        self.directory = adoption.root / "sources"
        for path in (self.directory, self.directory / "blobs", self.directory / "reviews"):
            path.mkdir(exist_ok=True, mode=0o700)
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError("Git source storage must be private")

    def root(self, alias):
        if not isinstance(alias, str) or alias not in self.roots:
            invalid("Select a registered repository.")
        root = self.roots[alias]
        if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()) != root.resolve():
            invalid("Expected a registered Git checkout root.")
        return root

    def refs(self, alias, fetch=False):
        root = self.root(alias)
        if fetch:
            if alias not in self.fetchable:
                raise APIError(403, "fetch_disabled", "The administrator has not enabled fetch for this repository.")
            git(root, "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                "-c", "protocol.ssh.allow=always", "-c", "protocol.file.allow=always",
                "fetch", "--no-recurse-submodules", "--no-write-fetch-head", "origin",
                "refs/heads/*:refs/remotes/origin/*")
        names = git(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/tags", "refs/remotes")
        return {"refs": ["HEAD", *(ref for ref in names.decode().splitlines() if REF.fullmatch(ref))]}

    def revision(self, root, ref):
        if not isinstance(ref, str) or not (ref == "HEAD" or REF.fullmatch(ref) or REV.fullmatch(ref)):
            invalid("Choose a branch, tag or full commit ID.")
        if ref != "HEAD" and not REV.fullmatch(ref):
            git(root, "check-ref-format", ref)
        return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

    def browse(self, alias, ref, path):
        root = self.root(alias)
        revision = self.revision(root, ref)
        if path != "":
            checked_path(path)
        entries = tree(root, revision, path)
        if len(entries) > MAX_PATHS:
            invalid("Choose a smaller directory.")
        return {"revision": revision, "entries": [{"name": name.rsplit("/", 1)[-1], "directory": row[1] == "tree"}
                for name, row in entries.items() if row[1] in ("tree", "blob") and
                re.fullmatch(r"[a-zA-Z0-9_+.-]+", name.rsplit("/", 1)[-1]) and not name.rsplit("/", 1)[-1].startswith(".")]}

    def preview(self, alias, ref, revision, path, destination):
        root = self.root(alias)
        if self.revision(root, ref) != revision:
            conflict("ref_changed", "The Git ref changed. Browse it again and review the new revision.")
        if path != "":
            checked_path(path)
        if not isinstance(destination, str):
            invalid("Expected a relative unit name.")
        directory_links = {}
        files = source_files(root, revision, path, destination, directory_links)
        verify_paths(files)
        tests = discover(files)
        if path.endswith("/Src") and not destination:
            tests = {key: value for key, value in tests.items() if value == path[len(PREFIX):-4]}
        if not destination and "/Src/" in path:
            unit, _, filename = path.removeprefix(PREFIX).partition("/Src/")
            test = f"{unit}/{filename}"
            tests = {test: unit} if test in tests and "groups/" + path[len(PREFIX):] in files else {}
        if not tests:
            invalid("No CTI cases found. Select the containing unit or supply an external destination.")
        manifest = {}
        for name, entry in files.items():
            if entry.link is not None:
                manifest[name] = {"link": entry.link}
                continue
            digest = sha256(entry.data)
            manifest[name] = {"sha256": digest, "mode": entry.mode}
            target = self.directory / "blobs" / digest
            if not target.exists():
                atomic_write(target, entry.data)
            elif sha256(read_file(target)) != digest:
                conflict("source_changed", f"Saved Git blob changed at {name}")
        review = {"repository": alias, "ref": ref, "revision": revision, "path": path,
                  "destination": destination, "files": manifest, "tests": tests, "directory_links": directory_links}
        raw = canonical(review)
        identifier = sha256(raw)
        atomic_write(self.directory / "reviews" / identifier, raw)
        return {"id": identifier, "revision": revision, "tests": sorted(tests), "files": len(files),
                "bytes": sum(len(entry.data or b"") for entry in files.values())}

    def review(self, identifier):
        if not isinstance(identifier, str) or not SHA256.fullmatch(identifier):
            invalid("Use the full Git source review ID.")
        raw = read_file(self.directory / "reviews" / identifier)
        if sha256(raw) != identifier:
            conflict("source_changed", "Saved Git source review changed.")
        return json.loads(raw)

    def active(self):
        path = self.directory / "catalog.json"
        return json.loads(read_file(path)) if path.exists() or path.is_symlink() else {}

    def enroll(self, identifier, tests):
        review = self.review(identifier)
        if (not isinstance(tests, list) or not tests or any(not isinstance(t, str) or t not in review["tests"] for t in tests)
                or len(tests) != len(set(tests))):
            invalid("Select distinct reviewed tests.")
        with self.adoption.locked():
            active = self.active()
            for test in tests:
                previous = active.get(test)
                if previous and previous["repository"] != review["repository"]:
                    conflict("source_conflict", f"{test} is managed by another Git repository.")
                active[test] = {"review": identifier, "repository": review["repository"],
                                "revision": review["revision"], "unit": review["tests"][test]}
            atomic_write(self.directory / "catalog.json", canonical(active))
        return {"id": identifier, "count": len(tests), "first": tests[0]}

    def materialize(self, identifier, base, unit=None, case=None):
        review = self.review(identifier)
        approved = {test: item["unit"] for test, item in self.active().items() if item["review"] == identifier}
        if not approved or (unit and unit not in approved.values()):
            invalid("Select an enrolled review and unit.")
        if unit:
            approved = {test: parent for test, parent in approved.items() if parent == unit}
        if any(name.startswith("groups/") or name == "dsl.json" for name in base):
            invalid("Use a worker packet without suite sources. The Git snapshot owns the groups tree.")
        entries = dict(base)
        if case:
            if case not in approved or not case.startswith("Regression/"):
                invalid("Select one enrolled standalone regression.")
            unit = approved[case]
            approved = {case: unit}
            prefix = "groups/" + unit + "/Src/"
            keep = prefix + case.rsplit("/", 1)[1]
            if (keep not in review["files"] or keep.endswith(".list")
                    or "groups/" + unit + "/tmconfig.list" in review["files"]
                    or any(path.startswith(prefix) and path.endswith(".list") for path in review["files"])):
                invalid("Use a complete unit for cases with source lists.")
        for name, item in review["files"].items():
            if case and name.startswith(prefix) and name != keep and path_is_peer_source(name[len(prefix):]):
                continue
            if unit and name.startswith("groups/") and not name.startswith("groups/" + unit + "/"):
                parent = PurePosixPath(name).parent
                if not name.endswith("/tmconfig") or parent not in PurePosixPath("groups/" + unit).parents:
                    continue
            if name in entries:
                invalid(f"Duplicate snapshot input {name}")
            if "link" in item:
                entries[name] = Entry(0o777, None, item["link"])
                continue
            data = read_file(self.directory / "blobs" / item["sha256"])
            if sha256(data) != item["sha256"]:
                conflict("source_changed", f"Saved Git blob changed at {name}")
            entries[name] = Entry(item["mode"], data)
        packet = pack(entries)
        archive_entries(packet, allow_links=True)
        source = {key: review[key] for key in ("repository", "ref", "revision", "path", "destination", "directory_links")}
        return packet, dict(source, review=identifier, files_sha256=sha256(canonical(review["files"]))), approved

    def request(self, action, body):
        if not isinstance(body, dict):
            invalid("Expected a Git source request.")
        alias = body.get("repository")
        fields = set(body)
        try:
            if action == "list" and not body:
                return {"repositories": [{"name": alias, "fetch": alias in self.fetchable}
                                         for alias in self.roots], "enrolled": self.active()}
            if action in ("refs", "fetch") and fields == {"repository"}:
                return self.refs(alias, fetch=action == "fetch")
            if action == "browse" and fields == {"repository", "ref", "path"}:
                return self.browse(alias, body["ref"], body["path"])
            if action == "preview" and fields == {"repository", "ref", "path", "revision", "destination"}:
                return self.preview(alias, body["ref"], body["revision"], body["path"], body["destination"])
            if action == "enroll" and fields == {"id", "tests"}:
                return self.enroll(body["id"], body["tests"])
        except APIError:
            raise
        except (OSError, StoreError, ValueError, UnicodeError) as exc:
            conflict("source_unavailable", "Verify the repository, saved objects and selected paths.")
        invalid("Unexpected Git request fields.")

    def resolve(self, path):
        match = re.fullmatch(r"/v1/repositories/(list|refs|fetch|browse|preview|enroll)", path)
        if match:
            return Route(write=lambda body: self.request(match[1], body), json_body=True, json_limit=LIMIT)


def register(config, name, checkout, fetch=False):
    """Operator-only onboarding. Browser requests can never supply a filesystem root."""
    service, _ = load_config(config)
    with service.locked():
        values = private_json(config, 16 * 1024)
        registrations = values.setdefault("repositories", {})
        if name in registrations or name == "default":
            invalid("Choose a new, unique repository name.")
        registrations[name] = {"checkout": str(checkout.resolve(strict=True)), "fetch": fetch}
        candidate = GitRepositories(service, registrations)
        candidate.refs(name)
        data = canonical(values)
        if len(data) > 16 * 1024:
            invalid("The private configuration exceeds 16 KiB.")
        atomic_write(config, data)


def main():
    parser = argparse.ArgumentParser(description="Register trusted Git repositories for Add tests.")
    parser.add_argument("--adoption-config", type=Path, required=True)
    parser.add_argument("--register", required=True, metavar="NAME")
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--allow-fetch", action="store_true", help="Allow explicit fetch of origin branches")
    args = parser.parse_args()
    try:
        register(args.adoption_config, args.register, args.checkout, args.allow_fetch)
    except (ValueError, OSError, StoreError) as exc:
        parser.error(str(exc))
    print("Registered. Restart the dashboard to load this repository.")


if __name__ == "__main__":
    main()
