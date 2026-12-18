"""Review and dispatch pinned Classic schedules through a trusted site account."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path, PurePosixPath
import re
from secrets import token_hex
import shlex
import stat
import subprocess
from threading import Thread, Timer
from time import monotonic

from .adoption import private_json
from .api import APIError
from .records import SHA256, canonical
from .store import atomic_write, sha256, sync_dir

SSH = "/usr/bin/ssh"
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
ACCOUNT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}")
ADDRESS = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,79}(?:@[A-Za-z0-9][A-Za-z0-9.-]{0,189})?")
OUTPUT_LIMIT = 64 * 1024
COMMAND_LIMIT = 96 * 1024
TIMEOUT = 24 * 60 * 60
UNKNOWN = "Check the launch machine and dTM status before considering another submission."
HELP = ("Choose all rows or individual options and view pairs. Validate checks the registered site schedule. "
        "Run starts the selected rows, ignoring the usual day and current view restrictions "
        "(-ignore_days and -no_match). Site dry run prints the expanded TM commands without starting tests or "
        "sending mail. Preview shows the exact command locally. Confirm contacts "
        "the site as the selected account. Optional email is for run notifications. Completion reports "
        "the scheduler command's exit status. Check test verdicts in the campaign report.")


def absolute(value):
    if (not isinstance(value, str) or not value.startswith("/") or value.startswith("//") or value == "/"
            or str(PurePosixPath(value)) != value or ".." in PurePosixPath(value).parts
            or not value.isprintable()):
        raise ValueError("Use a canonical absolute Classic site path")
    return value


def validate_site(config, schedules):
    if (not isinstance(config, dict) or set(config) != {"schema", "schedules"}
            or config["schema"] != "opencti.classic-start/v1"
            or not isinstance(config["schedules"], dict) or not config["schedules"]):
        raise ValueError("Expected an opencti.classic-start/v1 configuration")
    for name, target in config["schedules"].items():
        schedule = schedules.get(name)
        if (not schedule or schedule["schema"] != "opencti.classic-schedule/v1"
                or not isinstance(target, dict) or set(target) != {"tool", "schedule", "sha256", "launch_sha256", "machines"}
                or not absolute(target["tool"]).endswith("/tm-schedule.py")
                or absolute(target["schedule"]) != schedule["schedule"]
                or not isinstance(target["sha256"], str) or not SHA256.fullmatch(target["sha256"])
                or not isinstance(target["launch_sha256"], str) or not SHA256.fullmatch(target["launch_sha256"])
                or not isinstance(target["machines"], dict) or not target["machines"]):
            raise ValueError("Register the matching Classic export, tool, both tm-schedule.py --approval digests and launch machines")
        pairs = set()
        for row in schedule["rows"]:
            key = absolute(row["options"]), row["view"]
            if "," in key[0] or key in pairs or (key[1] and not key[1].isprintable()):
                raise ValueError("Use distinct, unambiguous options and view pairs in the Classic schedule")
            pairs.add(key)
        if not pairs:
            raise ValueError("The configured schedule has no rows")
        for host, accounts in target["machines"].items():
            if not HOST.fullmatch(host) or not isinstance(accounts, dict) or not accounts:
                raise ValueError("List approved SSH aliases and accounts")
            for user, emails in accounts.items():
                if (not ACCOUNT.fullmatch(user) or not isinstance(emails, list)
                        or any(not isinstance(address, str) or not ADDRESS.fullmatch(address) for address in emails)
                        or len(set(emails)) != len(emails)):
                    raise ValueError("List approved launch accounts and notification addresses")
    return config["schedules"]


def safe_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError("Keep the Classic start journal in a private directory")


def read_status(path):
    # A confirmation or output refresh can atomically replace status.json
    # during the private-file stability check. Retry only a changed inode.
    for attempt in range(3):
        before = path.lstat()
        try:
            return private_json(path, 2 * 1024 * 1024)
        except ValueError:
            if attempt == 2 or os.path.samestat(before, path.lstat()):
                raise


@contextmanager
def claim(directory):
    """Serialise confirmations across browser tabs and dashboard processes."""
    with open(directory / "lease", "rb", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW)) as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            yield stream.fileno()


class ClassicStart:
    def __init__(self, config, schedules, root):
        self.schedules = schedules
        self.sites = {}
        self.rows = {}
        if config is not None:
            self.config = Path(config)
            self.sites = validate_site(private_json(self.config, 128 * 1024), schedules)
            self.journal = Path(root) / "classic-start"
            self.journal.mkdir(mode=0o700, exist_ok=True)
            safe_directory(self.journal)
        for name, schedule in schedules.items():
            self.rows[name] = [{"id": sha256(canonical([name, row["options"], row["view"]])),
                                "options": row["options"], "view": row["view"]} for row in schedule["rows"]]

    def catalog(self):
        result = []
        for name, schedule in self.schedules.items():
            site = self.sites.get(name)
            machines = [{"name": host, "users": [{"name": user, "emails": emails} for user, emails in accounts.items()]}
                        for host, accounts in (site["machines"] if site else {}).items()]
            result.append({"name": name, "title": schedule["title"], "file": schedule["schedule"],
                           "enabled": bool(site), "machines": machines, "rows": self.rows[name], "help": HELP,
                           "reason": "" if site else "No site launch approval for this schedule. Configure --classic-start-config."})
        return {"schedules": result}

    def command(self, name, body):
        site = self.sites.get(name)
        if not site:
            raise APIError(403, "classic_start_disabled", "Site launch is unavailable for this schedule.")
        if (not isinstance(body, dict) or set(body) != {"mode", "machine", "user", "email", "row_ids"}
                or body["mode"] not in ("run", "validate", "dryrun")
                or not all(isinstance(body[key], str) for key in ("machine", "user", "email"))):
            raise APIError(400, "invalid_classic_start", "Choose a mode, account and options from the registered schedule.")
        machine, user, email = body["machine"], body["user"], body["email"]
        recipients = site["machines"].get(machine, {}).get(user)
        if recipients is None or (email and email not in recipients):
            raise APIError(403, "classic_identity_unavailable", "Choose an approved machine, account and notification address.")
        chosen = body["row_ids"]
        if (not isinstance(chosen, list) or not chosen or any(not isinstance(item, str) for item in chosen)
                or len(set(chosen)) != len(chosen)):
            raise APIError(400, "invalid_classic_rows", "Choose one or more distinct schedule rows.")
        selected = set(chosen)
        subset = [row["options"] + "," + row["view"] for row in self.rows[name] if row["id"] in selected]
        if len(subset) != len(chosen):
            raise APIError(409, "classic_selection_changed", "Refresh the options and views before reviewing.")
        action = "-validate" if body["mode"] == "validate" else "-run"
        remote = [site["tool"], "-s", site["schedule"], action, "-no_match", "-ignore_days",
                  "--exact-view", "--schedule-sha256", site["sha256"], "--launch-sha256", site["launch_sha256"]]
        if email:
            remote.extend(["-m", email])
        if body["mode"] == "dryrun":
            remote.append("-dryrun")
        # OpenSSH transports one shell command. Only the chosen configuration
        # and exported rows can supply arguments. Never interpolate request text.
        command = shlex.join([*remote, "--", *subset])
        if len(command.encode()) > COMMAND_LIMIT:
            # Avoid SSH's single-argument limit. The launcher verifies the original
            # ordered pairs before using the indices, even on a stale site export.
            indices = ",".join(str(i) for i, row in enumerate(self.rows[name]) if row["id"] in selected)
            command = shlex.join([*remote, "--row-indices", indices, "--selection-sha256", sha256(canonical(subset))])
        if len(command.encode()) > COMMAND_LIMIT:
            raise APIError(400, "classic_start_too_large", "Choose a smaller subset of this schedule.")
        return [SSH, "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=10",
                "-oClearAllForwardings=yes", "-oForwardAgent=no", "-l", user, "--", machine, command]

    def preview(self, name, body):
        command = self.command(name, body)
        identifier = token_hex(32)
        job = {"id": identifier, "status": "preview", "command": shlex.join(command),
               "output": "", "returncode": None, "truncated": False}
        try:
            directory = self.journal / identifier
            directory.mkdir(mode=0o700)
            (directory / "lease").touch(mode=0o600, exist_ok=False)
            atomic_write(directory / "request.json", canonical({"schedule": name, "body": body,
                         "revision": sha256(canonical([self.sites[name], self.schedules[name]]))}))
            atomic_write(directory / "status.json", canonical(job))
            sync_dir(self.journal)
        except OSError as exc:
            raise APIError(503, "classic_start_storage", "Could not save the private preview.") from exc
        return job

    def load(self, name, identifier):
        if name not in self.sites or not isinstance(identifier, str) or not SHA256.fullmatch(identifier):
            raise APIError(404, "unknown_classic_start", "Choose an existing schedule request.")
        directory = self.journal / identifier
        safe_directory(self.journal)
        safe_directory(directory)
        request = private_json(directory / "request.json", 2 * 1024 * 1024 + 1024)
        if request["schedule"] != name:
            raise APIError(404, "unknown_classic_start", "Choose an existing schedule request.")
        return directory, request

    def status(self, name, identifier):
        return self.check(name, identifier, confirm=False)

    def confirm(self, name, identifier):
        return self.check(name, identifier, confirm=True)

    def check(self, name, identifier, *, confirm):
        try:
            directory, request = self.load(name, identifier)
            path = directory / "status.json"
            if not confirm:
                saved = read_status(path)
                if saved["status"] != "running":
                    return saved
            with claim(directory) as lease:
                job = read_status(path)
                if lease is None:
                    # A concurrent confirmation can still be committing its
                    # running marker. Poll this ID until it has been published.
                    return {**job, "status": "running"} if job["status"] == "preview" else job
                if job["status"] == "running":
                    # The previous dashboard exited while SSH was active.
                    return {**job, "status": "unknown", "output": job["output"] + "\n" + UNKNOWN}
                if not confirm or job["status"] != "preview":
                    return job
                command = self.command(name, request["body"])
                current = validate_site(private_json(self.config, 128 * 1024), self.schedules)
                if (current.get(name) != self.sites[name]
                        or request["revision"] != sha256(canonical([self.sites[name], self.schedules[name]]))
                        or job["command"] != shlex.join(command)):
                    raise APIError(409, "classic_start_changed", "Site approval changed. Review the schedule again.")
                job = {**job, "command": shlex.join(command), "status": "running"}
                atomic_write(path, canonical(job))
                # The duplicate keeps the exclusive lease in the background
                # task. A stale running record after a crash is never reissued.
                worker_lease = os.dup(lease)
                try:
                    Thread(target=self.execute, args=(directory, worker_lease, command, job), daemon=True).start()
                except RuntimeError:
                    os.close(worker_lease)
                    raise
                return job
        except APIError:
            raise
        except FileNotFoundError as exc:
            raise APIError(404, "unknown_classic_start", "Choose an existing schedule request.") from exc
        except (KeyError, OSError, TypeError, RuntimeError, ValueError) as exc:
            raise APIError(503, "classic_start_storage", "Check the private Classic start journal before retrying.") from exc

    @staticmethod
    def execute(directory, lease, command, job):
        output = bytearray()
        truncated = False
        location = directory / "status.json"

        def save(status, code=None, message=""):
            atomic_write(location, canonical({**job, "status": status, "returncode": code, "truncated": truncated,
                                              "output": output.decode(errors="replace") + message}))

        try:
            try:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            except OSError:
                save("failed", message="Could not start the configured SSH client.")
                return
            deadline = Timer(TIMEOUT, process.kill)
            deadline.daemon = True
            deadline.start()
            try:
                with process:
                    next_write = monotonic() + 1
                    for block in iter(lambda: process.stdout.read1(16384), b""):
                        output.extend(block)
                        if len(output) > OUTPUT_LIMIT:
                            del output[:-OUTPUT_LIMIT]
                            truncated = True
                        if monotonic() >= next_write:
                            save("running")
                            next_write = monotonic() + 1
            finally:
                deadline.cancel()
            code = process.returncode
            if code < 0 or code == 255:
                save("unknown", code, "\n" + UNKNOWN)
            else:
                save("completed" if code == 0 else "failed", code)
        except OSError:
            # Loss of the journal or pipe cannot authorize resubmission.
            pass
        finally:
            os.close(lease)
