"""Compare deployed CGI sources and caller references with the merged PR #109 tree."""

from collections import Counter, defaultdict
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "b97e255c5dc6db646eadbf06b37ecb17e2ff37d1"
P1_RETIRED = {"describe-cti-options.cgi", "describe-test-results.cgi", "cti-session-identity.cgi"}
RETIRED = P1_RETIRED | {"bucketize.cgi", "get-build-log.cgi", "get-triage-log-file.cgi",
                        "awk_show_failures.sh", "awk_show_failures_group.sh", "webserver_run.pl",
                        "webserver_run.cgi"}
EXCLUDED = {".github", "validation", "tests", "doc", "output", "skills"}
REFERENCE = re.compile(rb"(?<![\w.-])([\w-]+\.cgi|awk_show_failures(?:_group)?\.sh|webserver_run\.pl)(?![\w.-])")
# These functions build a CGI URL from a literal stem, sometimes on the next line.
BUILDERS = {"cti/classic_schedules.py": "link", "cti/classic_failures.py": "classic"}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def source(name):
    path = Path(name)
    return (path.parts[0] not in EXCLUDED and "node_modules" not in path.parts
            and path.suffix.lower() not in {".md", ".pdf", ".png", ".gz", ".zip"})


def sources(historical):
    if historical:
        with tarfile.open(fileobj=BytesIO(git("archive", BASE))) as archive:
            for entry in archive:
                if entry.isfile() and source(entry.name):
                    yield entry.name, archive.extractfile(entry).read()
    else:
        for name in sorted(set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0"))):
            if name and source(name):
                path = ROOT / name
                if not path.is_symlink() and path.is_file():
                    yield name, path.read_bytes()


def scan(historical):
    endpoints, callers, helpers = {}, defaultdict(set), set()
    for name, data in sources(historical):
        path = Path(name)
        if path.suffix == ".cgi":
            assert path.name not in endpoints, name
            first = data.split(b"\n", 1)[0]
            engine = "Perl" if b"perl" in first else "Python" if b"python" in first else "unknown"
            endpoints[path.name] = (name, engine)
        if path.name in RETIRED and path.suffix != ".cgi":
            helpers.add(path.name)
        if b"\0" in data:
            continue
        refs = {part.decode() for part in REFERENCE.findall(data)}
        if name in BUILDERS:
            pattern = rb"\b" + BUILDERS[name].encode() + rb"""\(\s*["']([\w-]+)["']"""
            refs.update(part.decode() + ".cgi" for part in re.findall(pattern, data))
        for ref in refs - {path.name}:
            callers[ref].add(name)
    return endpoints, callers, helpers


def main():
    old, before, helpers = scan(True)
    current, after, remaining = scan(False)
    assert len(old) == 21 and set(old) - set(current) == RETIRED - helpers
    assert not remaining and not (set(current) - set(old)), "Update the web cutover inventory"
    for name in RETIRED:
        assert not after[name], (name, after[name])
        expected = {"www/cgi-bin/bucketize.cgi"} if name.endswith(".sh") else set()
        if name == "webserver_run.cgi":
            expected = {"bin/www/webserver_run.pl"}
        if name == "get-build-log.cgi":
            expected = {"Scripts/utils/docVarTestPostRunHook.pl"}
        if name in P1_RETIRED:
            expected = {"cti-session-identity.cgi": {"www/js/cti-sessions.js"},
                        "describe-test-results.cgi": {"cti/classic_failures.py", "www/cgi-bin/show-failures.cgi"},
                        "describe-cti-options.cgi": {"www/cgi-bin/addtest.cgi"}}[name]
        assert before[name] == expected, (name, before[name])
    print("endpoint\tinterpreter\tstatus\treferences_before\treferences_now")
    for endpoint in sorted(old):
        path, engine = old[endpoint]
        if endpoint in current:
            assert current[endpoint] == (path, engine), "Reassess changed CGI implementations"
        print(path, engine, "retired" if endpoint in RETIRED else "retained",
              ",".join(sorted(before[endpoint])) or "-", ",".join(sorted(after[endpoint])) or "-", sep="\t")
    print(f"{len(old)} original endpoints, {len(current)} retained {dict(Counter(e for _, e in current.values()))}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
