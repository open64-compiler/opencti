"""Coordinate Classic and managed admission through a private local directory."""
from hashlib import sha256
import json
import os
import stat
from pathlib import Path
import time
from uuid import uuid4

from .dtm_pools import check, save
from .store import sync_dir


class HostClaims:
    """Called under the controller and spool locks. Claims survive process loss."""

    def __init__(self, root, shared, config, direct):
        self.shared = shared
        self.directory = Path(config["host_authority_file"] + ".claims")
        check(not self.directory.is_symlink() and self.directory.is_dir()
              and self.directory.stat().st_uid == os.getuid()
              and self.directory.stat().st_mode & 0o7777 == 0o700, "Expected private host claims directory")
        self.groups = {}
        for host, group in shared.items():
            self.groups.setdefault(group, set()).add(host)
        self.targets = config.get("linux_hosts" if direct else "ssh_hosts", {})
        self.physical = config.get("physical_hosts", {})
        path = root / "host-owner.json"
        if not path.exists():
            save(path, uuid4().hex)
        # A copied spool must not inherit the original controller's authority.
        owner = json.loads(path.read_bytes()) + " " + str(root.resolve())
        self.token = b"managed " + sha256(owner.encode()).hexdigest().encode()
        self.owned = {g for g in self.groups if self.read(g) == self.token}
        self.next_check = 0
        self.wanted = set()

    def read(self, group):
        path = self.directory / group
        try:
            meta = path.lstat()
            if not stat.S_ISREG(meta.st_mode) or meta.st_size > 128:
                return b""
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def verify_aliases(self, profiles, samples):
        # A second compiler profile on a known engine cannot bypass its claim.
        identities = {}
        for host in profiles:
            target = self.targets.get(host, {})
            configured = target.get("host_id") or target.get("engine") or "local"
            for key in (configured, samples.get(host, {}).get("engine")):
                if key:
                    identities.setdefault(key, set()).add(self.shared.get(host))
        for spec in self.physical.values():
            check(len({self.shared.get(h) for h in spec["profiles"]}) <= 1,
                  "Group all shared physical host profiles in the same authority row")
        check(all(len(groups) == 1 for groups in identities.values()),
              "Group all shared engine profiles in the same authority row")

    def demand(self, state):
        now = time.time()
        return {self.shared[h] for h, grant in state["grants"].items()
                if h in self.shared and state["machines"].get(h) == "enabled"
                and (not grant["expires"] or grant["expires"] > now)}

    def prepare(self, state, samples):
        self.verify_aliases(state["profiles"], samples)
        self.wanted = self.demand(state)
        self.verify_ownership()
        for group in self.wanted - self.owned:
            try:
                with (self.directory / group).open("xb") as marker:
                    marker.write(self.token)
                    marker.flush()
                    os.fsync(marker.fileno())
                sync_dir(self.directory)
                self.owned.add(group)
            except FileExistsError:
                continue
        available = self.owned & self.wanted
        return {host for host, group in self.shared.items() if group not in available}

    def verify_ownership(self):
        for group in self.owned:
            check(self.read(group) == self.token, "Shared host claim changed. Stop and reconcile.", 503)

    def tick(self, controller):
        if time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 1
        self.verify_ownership()
        inv = controller.inventory
        if self.demand(inv.state) != self.wanted or any(
                self.read(g) is None for g in self.wanted - self.owned):
            inv.apply()
        if not self.owned - self.wanted:
            return
        if any(job["state"] == "unknown" for job in controller.jobs.values()):
            return
        busy = {t.get("machine") for job in controller.jobs.values()
                for t in job["tasks"].values() if t["state"] == "running"}
        busy.update(c["machine"] for c in controller.gpu.claims().values())
        busy.update(e.machine for e in controller.fleet.active.values())
        for row in controller.reservations.rows:
            if row["state"] == "active":
                busy.update(row["profiles"])
        for group in self.owned - self.wanted:
            hosts = self.groups[group]
            if hosts & busy or controller.command("DRAINED", *sorted(hosts)) != "DRAINED":
                continue
            controller.fleet.trim(inv.state)
            if any(controller.fleet.idle[h] for h in hosts):
                continue
            check(self.read(group) == self.token, "Shared host claim changed. Stop and reconcile.", 503)
            (self.directory / group).unlink()
            sync_dir(self.directory)
            self.owned.remove(group)
            inv.unavailable.update(hosts)

    def snapshot(self):
        status = {}
        for group, hosts in self.groups.items():
            token = self.read(group)
            if token is None:
                owner = "Free"
            elif token == self.token and group in self.owned:
                owner = "Managed" if group in self.wanted else "Managed draining"
            elif token.startswith(b"classic "):
                owner = "Classic"
            elif token.startswith(b"performance "):
                owner = "Classic benchmark"
            else:
                owner = "Other or unverified"
            for host in hosts:
                status[host] = owner
        return status
