"""Run the Git tutorial's published commands and the dashboard services they use."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
from tempfile import mkdtemp
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cti.adoption import load_config
from cti.backends.docker import DockerWorker
from cti.catalog import Catalog
from cti.native_catalog import prepare, retained_plan
from cti.native_harness import execute
from cti.store import Store, canonical, sha256
from cti.test_launcher import TestLauncher
from lab_cleanup import release_resources

GUIDE = (ROOT / "doc/guide/git-test-tutorial.md").read_text()
GSL = "Applications/GSLConst"
SPEC = "Perf/CPU2017/505.mcf_r"
ANSWER = (b"light travel time from Earth to Mars:\n"
          b"minimum = 4.3 minutes\nmaximum = 21.0 minutes\n")


def snippet(marker):
    """Identify a fenced example by content so reordering the lessons is safe."""
    blocks = re.findall(r"^```(?:sh|dockerfile)\n(.*?)^```$", GUIDE, re.M | re.S)
    matches = [block for block in blocks if marker in block]
    if len(matches) != 1:
        raise ValueError(f"Expected one tutorial example containing {marker!r}, found {len(matches)}")
    return matches[0]


class Lab:
    def __init__(self, root, dashboard=False):
        self.root = root
        self.dashboard = dashboard
        self.browser = None
        self.store = None
        self.image_tags = []
        self.unconfirmed_groups = set()
        tag = "opencti:git-tutorial-" + uuid.uuid4().hex
        self.expected_paths = {
            "cti": ROOT, "suite": root / "suite", "state": root / "results",
            "adoption": root / "adoption.json", "config": root / "config.json",
        }
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_") and k not in self.expected_paths}
        self.env.update(
            GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Tutorial", GIT_COMMITTER_NAME="Tutorial",
            GIT_AUTHOR_EMAIL="tutorial@example.invalid", GIT_COMMITTER_EMAIL="tutorial@example.invalid",
            worker=tag, site_worker=tag + "-site", lab=str(root),
        )

    def shell(self, script, reply=""):
        subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=ROOT, env=self.env,
                       input=reply, text=True, check=True)

    def build_image(self, key, command):
        # Docker may have tagged the image before the build client was interrupted.
        self.image_tags.append(self.env[key])
        self.shell(command)

    def remove_images(self):
        """Try every lab tag without forcing removal of an image held by a worker."""
        clean = True
        for tag in reversed(self.image_tags):
            try:
                result = subprocess.run(["docker", "image", "rm", tag], timeout=5,
                                        capture_output=True, text=True, errors="replace")
            except (OSError, subprocess.TimeoutExpired) as exc:
                reason = str(exc)
            else:
                if result.returncode == 0 or "No such image:" in result.stderr:
                    continue
                reason = f"exit {result.returncode} {result.stderr.strip()}"
            clean = False
            print(f"Docker image cleanup failed for {tag} ({reason}). "
                  f"Check for a retained worker before retrying docker image rm {tag}.",
                  file=sys.stderr, flush=True)
        return clean

    def close(self):
        """Keep the registries until both the local processes and Docker users are gone."""
        try:
            if self.unconfirmed_groups:
                print(f"Unconfirmed process groups {sorted(self.unconfirmed_groups)}. "
                      f"Retained private lab at {self.root} and tags {self.image_tags}", file=sys.stderr)
                return False
            if self.store is not None and not release_resources(self.store):
                print(f"Retained private lab at {self.root} and tags {self.image_tags}", file=sys.stderr)
                return False
            clean = self.remove_images()
            shutil.rmtree(self.root)
            return clean
        except Exception as exc:
            # A cleanup error must not replace the original failure or interruption.
            print(f"Cleanup failed for {self.root} (tags {self.image_tags}): {exc}", file=sys.stderr)
            return False

    def probe(self, kind, command, mounts=()):
        # An interrupted docker run --rm can leave a created, never-started
        # container. Use the worker's named, ownership-checked cleanup here too.
        worker = DockerWorker(self.env["image"], platform="linux/arm64")
        # Docker may finish creation after an interrupted client has already
        # checked for the container. Deliver a pending stop after the bounded
        # probe and its cleanup, before creating the practice repository.
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        try:
            status, output, state = worker.run(uuid.uuid4().hex, f"tutorial-{kind}-probe",
                                               command, mounts, timeout=5)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)
        if status or state != "exited":
            hint = " Use rootless Docker on Linux." if kind == "mount" else ""
            raise RuntimeError(f"{kind} probe failed ({state}, exit {status}).{hint} {output.decode(errors='replace')}")
        return output

    def setup(self):
        # Keep the guide's worker tag and any existing practice dashboard untouched.
        tag = "worker=opencti:git-tutorial-arm64"
        self.build_image("worker", snippet(tag).replace(tag, ""))
        inspect, version = snippet("gcc -dumpfullversion").split('docker run --rm --network none "$image" ')
        self.shell(inspect + '\nprintf %s "$image" > "$lab/image"\n')
        self.env["image"] = (self.root / "image").read_text()
        print(self.probe("gcc", shlex.split(version)).decode().strip(), flush=True)
        self.probe("mount", ["/bin/sh", "-ec", "cat /probe/image > /probe/copy"], [(self.root, "/probe", False)])
        if (self.root / "copy").read_text() != self.env["image"]:
            raise RuntimeError("The worker could not copy the private lab's image ID")
        self.setup_repository()
        service, _ = load_config(Path(self.env["adoption"]))
        self.repos = service.repositories
        self.store = Store(self.env["state"])

    def setup_repository(self):
        # Check the guide's assignments before Git writes to the practice checkout.
        temp = "lab=$(mktemp -d /tmp/opencti-git.XXXXXXXX)"
        setup = snippet(temp).replace(temp, "")
        start = setup.index("git init")
        # Prefix each value with NUL to separate paths from the guide's printed output.
        args = " ".join(f'"${name}"' for name in self.expected_paths)
        script = f"{setup[:start]}\nprintf '\\0%s' {args}"
        output = subprocess.check_output(["bash", "-eo", "pipefail", "-c", script],
                                         cwd=ROOT, env=self.env)
        values = dict(zip(self.expected_paths, os.fsdecode(output).split("\0")[1:]))
        for name, path in self.expected_paths.items():
            if values.get(name) != str(path):
                raise ValueError(f"Expected tutorial ${name} to be {path}, got {values.get(name)!r}")
        self.env.update(values)
        self.shell(setup[start:])

    def build_site(self):
        context = self.root / "site"
        shutil.copytree(HERE / "spec", context)
        (context / "prep").write_text(snippet("cfg=/tmp/cpu2017-config"))
        with (context / "Dockerfile").open("a") as stream:
            stream.write("\n" + snippet("RUN test -f /opt/cpu2017/config/site.cfg"))
        self.build_image("site_worker", 'docker build --network none --platform linux/arm64 '
                         '--build-arg WORKER="$worker" -t "$site_worker" "$lab/site"')

    def enroll(self, alias, path, test, destination="", ref="HEAD"):
        checkout = ROOT if alias == "default" else self.root / "suite"
        revision = subprocess.check_output(["git", "rev-parse", ref + "^{commit}"],
                                           cwd=checkout, env=self.env, text=True).strip()
        if self.browser:
            review = self.browser("enroll", alias=alias, ref=ref, revision=revision,
                                  path=path, destination=destination, test=test)
        else:
            review = self.repos.preview(alias, ref, revision, path, destination)
            self.repos.enroll(review["id"], [test])
        assert review["tests"] == [test], review
        assert review["revision"] == revision, review
        assert self.repos.active()[test]["review"] == review["id"]
        print(f"Enrolled {test} from {alias} at {revision} ({review['files']} files)", flush=True)
        return review

    def register(self, packet, review):
        helper = snippet("register_tutorial_plan()")
        commands = snippet(f"register_tutorial_plan {packet} --")
        self.shell(helper + "\n" + commands, review["id"] + "\n")
        plan = json.loads((self.root / f"{packet}.plan.json").read_bytes())
        source = plan["git_source"]
        assert source["revision"] == review["revision"] and source["review"] == review["id"]
        assert [test["id"] for test in plan["tests"]] == review["tests"]
        return plan

    def run(self, plan, phases, *, failure=False, scheduled=False):
        test = plan["tests"][0]["id"]
        status = "failed" if failure else "passed"
        tag = "DiffPgmOut" if failure else "SuccessExec"
        if self.browser:
            if scheduled:
                before = self.store.records()
                self.browser("start", test=test, plan=plan["id"], options=str(self.root / "lno/run.opt"))
                assert self.store.records() == before, "Reviewing a schedule changed the results store"
            run = self.browser("submit", test=test, review=plan["git_source"]["review"],
                               image=plan["image_id"], phases=phases, status=status, tag=tag, scheduled=scheduled)
            aid = run["attempt"]
        else:
            run = prepare(self.store, plan["id"])
            attempt, = execute(self.store, run["run_key"])["attempts"]
            aid = attempt["id"]
            assert attempt == dict(run["attempts"][0], status=status, tag=tag), attempt
        catalog = Catalog(self.store)
        saved = catalog.items["attempt"][aid]
        assert (saved["run_id"], saved["test"], saved["status"], saved["raw_tag"]) == (
            run["run_id"], test, status, tag), saved
        check_completion(catalog, run, status)
        if self.browser:
            # Submit tests derives a new plan from the selected operator plan.
            launched = retained_plan(self.store, catalog.portable[aid][2]["plan.json"])
            assert launched["launch_parent_plan"] == plan["id"]
            for key in ("git_source", "inputs_sha256", "image_id"):
                assert launched[key] == plan[key], key
            if scheduled:
                check_scheduled_submission(before, catalog.records, run, test, launched)
        else:
            assert catalog.portable[aid][2]["plan.json"] == plan["id"]
        files = {entry["path"]: self.store.read_object(entry["sha256"])
                 for entry in catalog.manifests[aid]["entries"]}
        observed = json.loads(files["observation.json"])["phases"]
        assert [p["phase"] for p in observed] == phases, observed
        if self.browser and failure:
            assert run["preview"] == files["compare.results"].decode()
        print(f"{test} {tag} ({', '.join(phases)})", flush=True)
        return aid, files


def check_scheduled_submission(before, after, run, test, launched):
    """One confirmation must produce one new ticket for the approved preset."""
    previous = dict(TestLauncher.tickets(before))
    tickets = dict(TestLauncher.tickets(after))
    added = tickets.keys() - previous.keys()
    assert added == {run["submission"]}, f"Expected one new schedule submission, got {added}"
    ticket = tickets[run["submission"]]
    job, = ticket["jobs"]
    assert job["run_id"] == run["run_id"] and job["tests"] == [test], job
    assert ticket["selection"]["preset"] == launched["launch_settings"]["options"]["Preset"] == "Classic schedule · lno"


def check_completion(catalog, run, status):
    """Check the submitted run independently of the attempt verdict and browser."""
    key = run["run_key"]
    _, _, errors, _ = TestLauncher.index(catalog.records)
    assert key not in errors, f"Launcher error for {key}: {errors[key]}"
    saved = catalog.items["run"][run["run_id"]]
    totals = [1, 0, 1] if status == "failed" else [1, 1, 0]
    assert (saved["label"], saved["state"], saved["totals"]) == (key, "completed", totals), saved


def check_compile(files, source, optimization):
    step, = json.loads(files["observation.json"])["phases"][0]["steps"]
    argv = step["argv"]
    assert argv[0] == "/usr/bin/gcc" and "-c" in argv and argv[-1] == source, argv
    # Another -O option could override the one inherited from the case settings.
    levels = [arg for arg in argv if arg.startswith("-O")]
    assert levels == [optimization], f"Expected {source} at {optimization}, observed {argv}"


def regressions(lab):
    # Bound transient HTTP failures while keeping the tutorial's checksum check.
    lab.shell('curl() { command curl --retry 3 --max-time 30 "$@"; }\n'
              + snippet("gcc-mirror/gcc/releases/gcc-13.3.0"))
    review = lab.enroll("practice", "gcc/compile", "Regression/GCCCompile/complex-1.c",
                        "Regression/GCCCompile")
    _, files = lab.run(lab.register("gcc", review), ["compile"])
    check_compile(files, "complex-1.c", "-O0")
    assert sha256(files["complex-1.c"]) == "f1f2fe9e4782e558a8f24c78885e932998f431b5fc3ad10bc527a0e71f464685"
    assert files["complex-1.o"].startswith(b"\x7fELF")


def lno(lab):
    case = "Regression/lno/bug15841.c"
    review = lab.enroll("default", "cti_groups/Regression/lno/Src/bug15841.c", case)
    plan = lab.register("lno", review)
    return plan, run_lno(lab, plan)


def run_lno(lab, plan, *, scheduled=False):
    aid, files = lab.run(plan, ["compile", "link", "run", "compare"], scheduled=scheduled)
    check_compile(files, "bug15841.c", "-O3")
    assert files["bug15841.out"] == files["bug15841.out.master"] == b"\n3\n\n"
    return aid


def perf(lab):
    review = lab.enroll("default", "cti_groups/Perf/ex1", "Perf/ex1")
    plan = lab.register("perf", review)
    assert plan["git_source"]["directory_links"]["groups/Perf/ex1/Src/bin"] == "../../bin"
    _, files = lab.run(plan, ["setup", "compile", "run"])
    assert files["run/00000001/ex1.out"] == files["data/test/output/ex1.out"] == b"98\n"
    assert files["compare.results"] == b""


def spec_wrapper(lab):
    lab.build_site()
    lab.shell(snippet("unit=wrappers/cpu2017/505.mcf_r"))
    review = lab.enroll("practice", "wrappers/cpu2017/505.mcf_r", SPEC, SPEC)
    plan = lab.register("spec", review)
    # Also exercise the Makefile directly, so the harness's own marker checks
    # cannot hide a wrapper that accepts an absent or symlinked comparison.
    lab.shell(r"""
        git -C "$suite" archive HEAD:wrappers/cpu2017/505.mcf_r |
          docker run --rm -i --read-only --network none --cap-drop ALL --user 1200:1200 \
            --tmpfs /tmp:rw,exec,nosuid,nodev,size=64m "$site_worker" \
            sh -ec 'cd /tmp && tar xf - && python3 /opt/site/guards.py'
    """)
    tokens = set()
    for _ in range(2):
        _, files = lab.run(plan, ["compile", "run"])
        assert files["compare.results"] == b""
        token, = re.findall(rb"^SPEC stand-in build ([a-f0-9]{32})$", files["compile.0.stdout"], re.M)
        assert b"SPEC stand-in validate " + token in files["run.0.stdout"].splitlines()
        assert token not in tokens, "SPEC configuration reused between attempts"
        tokens.add(token)
        assert not any(Path(name).name in {"site.cfg", "site.cfg.bak", ".flags", "example"}
                       for name in files), "Private site files were collected"


def replay(store, aid, revision, diff, browser=None, *, reopen=False):
    """Use the dashboard's fresh-session action with only the saved evidence."""
    before = Catalog(store, session_state=store.root / "debug-sessions")
    route = f"/v1/attempts/{aid}/triage"
    page = before.resolve(route, "", {}, enable_replay=True).read()
    assert page["replay_available"] and page["terminal_available"] and not page["missing"], page
    assert page["revision"] == revision and page["diagnostic"] == diff.decode(), page
    if browser:
        attempt = before.items["attempt"][aid]
        assert (attempt["test"], attempt["status"], attempt["raw_tag"]) == (GSL, "failed", "DiffPgmOut")
        run = attempt["run_id"]
        result = browser("reopen" if reopen else "replay", attempt=aid, run=run,
                         label=before.items["run"][run]["label"], test=GSL, revision=revision, diff=diff.decode())
    else:
        result = before.resolve(route + "-replay", "", {}, enable_replay=True).write({})
    assert result["cleaned_up"] and result["diagnostic_match"], result
    assert (result["outcome"], result["failure_phase"]) == ("failed", "run"), result
    assert [step["name"] for step in result["phases"]] == ["compile", "run"], result
    assert result["phases"][0]["exit_code"] == 0 and result["phases"][1]["exit_code"] != 0, result
    assert diff.decode() in result["phases"][-1]["output"], result
    assert not os.path.lexists(store.root / "debug-sessions" / result["session_id"]), "Replay session retained"
    store.recover()
    assert store.records() == before.records, "Replay changed saved records or submitted a new run"
    print("Fresh GSL replay matched the saved diff and left all attempts unchanged.")
    return result["session_id"]


def reopen_failure(lab, failure, records, previous_session):
    """Reopen the original failed run after the submitting dashboard has stopped."""
    from dashboard import browser_session

    offline = [lab.root / "suite", lab.root / "enrollment"]
    with browser_session(lab, replay_only=True) as browser:
        assert not any(map(os.path.lexists, offline)), "Restart restored a Git checkout or enrollment cache"
        assert lab.store.records() == records, "Saved evidence changed before reopening the failure"
        session = replay(lab.store, *failure, browser=browser, reopen=True)
        assert session != previous_session, "Restarted dashboard reused the earlier replay session"
    assert lab.store.records() == records, "Restarted dashboard changed the saved results"
    assert not any(map(os.path.lexists, offline)), "Replay restored a Git checkout or enrollment cache"
    print("Restarted dashboard reopened the original GSL failure from Run history and replayed it independently.")


def retry_interrupted_replay(lab, failure, records, interrupted_session):
    """Retry in a new dashboard only after the interrupted lab is safe to reuse."""
    if lab.unconfirmed_groups:
        raise RuntimeError(f"Cannot retry with unconfirmed process groups: {sorted(lab.unconfirmed_groups)}")
    registry = lab.store.root / "debug-sessions"
    # Cleanup is scoped to this disposable store. Never sweep a different session.
    if any(path.name != interrupted_session for path in registry.glob("*")):
        raise RuntimeError("Unexpected session in the interrupted replay lab")
    if not release_resources(lab.store):
        raise RuntimeError("Cannot retry while interrupted replay resources are unconfirmed")
    assert not list(registry.glob("*")), "Interrupted replay workspace still present"
    assert lab.store.records() == records, "Cleanup changed the original evidence before retry"
    reopen_failure(lab, failure, records, interrupted_session)
    assert not list(registry.glob("*")), "Retry retained a replay workspace"


def application(lab):
    # Enroll the full suite. Only the small GSLConst unit fits the tutorial worker.
    full = "Applications/gsl-1.14"
    review = lab.enroll("default", "cti_groups/" + full, full)
    if lab.browser:
        lab.browser("unregistered", test=full, review=review["id"])
    lab.shell(snippet("unit=cti_groups/Applications/GSLConst"))
    path = "cti_groups/" + GSL
    good = lab.enroll("practice", path, GSL)
    first, files = lab.run(lab.register("gsl", good), ["compile", "run"])
    assert files["const.out"] == files["actual.out"] == ANSWER and files["compare.results"] == b""
    original = Catalog(lab.store).manifests[first]

    lab.shell(snippet("git switch -c practice-output-change"))
    bad = lab.enroll("practice", path, GSL)
    assert bad["revision"] != good["revision"]
    failed, files = lab.run(lab.register("gsl", bad), ["compile", "run"], failure=True)
    captured = attempt_snapshot(lab.store, failed)
    assert files["const.out"] == ANSWER
    assert files["actual.out"] == ANSWER.replace(b"minimum =", b"minimum time =")
    diff = files["compare.results"]
    assert b"-minimum = 4.3 minutes\n+minimum time = 4.3 minutes\n" in diff, diff

    restored = lab.enroll("practice", path, GSL, ref=good["revision"])
    assert restored["revision"] == good["revision"]
    last, files = lab.run(lab.register("gsl", restored), ["compile", "run"])
    assert last != first and files["actual.out"] == ANSWER and files["compare.results"] == b""
    assert Catalog(lab.store).manifests[first] == original
    assert attempt_snapshot(lab.store, failed) == captured, "Restoring the passing revision changed the failure"
    # Replay after restoring the passing revision and taking the practice checkout offline.
    (lab.root / "suite").rename(lab.root / "offline")
    (lab.root / "enrollment").rename(lab.root / "offline-enrollment")
    return failed, bad["revision"], diff


def attempt_snapshot(store, aid):
    """Freeze the original attempt after the store verifies its referenced objects."""
    catalog = Catalog(store)
    return canonical({
        "attempt": catalog.items["attempt"][aid],
        "phases": {key: phase for key, phase in catalog.items["phase"].items() if phase["attempt_id"] == aid},
        "manifest": catalog.manifests[aid],
        "replay": catalog.portable[aid],
    })


def run_examples(lab):
    lab.setup()
    if lab.dashboard:
        from dashboard import browser_session, schedule_options, site_start
        site_start(lab)
    with (browser_session(lab) if lab.dashboard else nullcontext()) as lab.browser:
        regressions(lab)
        plan, first = lno(lab)
        if lab.dashboard:
            original = attempt_snapshot(lab.store, first)
    # Schedule bindings are read at startup. Drain the first server before
    # reopening the same private store with the Git plan registered above.
    session = browser_session(lab, **schedule_options(lab, plan)) if lab.dashboard else nullcontext()
    with session as lab.browser:
        if lab.dashboard:
            assert attempt_snapshot(lab.store, first) == original, "Original LNO evidence changed during dashboard restart"
            print("Dashboard restart preserved the original LNO attempt, phases, manifest and replay inputs.", flush=True)
            second = run_lno(lab, plan, scheduled=True)
            assert second != first
            assert attempt_snapshot(lab.store, first) == original, "Original LNO evidence changed during Start tests"
            print("Start tests submitted one fresh Git attempt and preserved the original.", flush=True)
        perf(lab)
        spec_wrapper(lab)
        failure = application(lab)
        records = lab.store.records()
        previous_session = replay(lab.store, *failure, browser=lab.browser)
    if lab.dashboard:
        reopen_failure(lab, failure, records, previous_session)


def main(dashboard=False):
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable validation checks.")
    DockerWorker.require_local()
    directory = mkdtemp(prefix="opencti-git-", dir=os.environ.get("TMPDIR", "/tmp"))
    lab = Lab(Path(directory).resolve(), dashboard)
    try:
        run_examples(lab)
    finally:
        clean = lab.close()
    # A test failure or interruption keeps its original traceback and exit status.
    if not clean:
        raise SystemExit(1)


def terminate(signum, frame):
    # Let the same finally block run on SIGTERM as on Ctrl-C.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dashboard", action="store_true",
                        help="Use Chromium for enrollment, Start tests, submission, results and replay")
    main(parser.parse_args().dashboard)
