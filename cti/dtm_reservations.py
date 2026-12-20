"""Exclusive machine leases ordered by priority. Java fences admission under Pool.class."""
import json
import re
import time

from .dtm_mail import publish
from .dtm_pause import parked
from .dtm_pools import check, name, save
from .store import canonical

LIVE = {"waiting", "active"}
ADDRESS = re.compile(r"[a-zA-Z0-9_+-]+(?:\.[a-zA-Z0-9_+-]+)*@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*")


class Reservations:
    def __init__(self, managed):
        self.m = managed
        self.path = managed.root / "reservations.json"
        self.rows = json.loads(self.path.read_bytes()) if self.path.exists() else []
        self.enabled = managed.config.get("performance_hosts", managed.inventory.state.get("performance", []))
        check(isinstance(self.enabled, list) and all(name(h) in managed.inventory.state["profiles"]
                                                    for h in self.enabled) and len(set(self.enabled)) == len(self.enabled),
              "Invalid or duplicate performance host")
        self.mail = managed.config.get("reservation_mail", {})
        check(isinstance(self.mail, dict) and all(actor in managed.users and isinstance(address, str)
              and len(address) <= 254 and ADDRESS.fullmatch(address)
              for actor, address in self.mail.items()), "Invalid reservation_mail account or address")
        self.held = set()
        self.blocked = set()
        self.next_check = 0
        self.tick(force=True)

    def aliases(self, host):
        """Cover all compiler profiles, local aliases and physical inventory members."""
        m = self.m
        samples = m.fleet.hosts.samples
        groups = {}
        for h in m.inventory.state["profiles"]:
            spec = m.config.get("linux_hosts" if m.direct else "ssh_hosts", {}).get(h, {})
            keys = {("id", spec.get("host_id") or spec.get("engine") or "local")}
            if "host_authority_file" in m.config:
                keys.add(("authority", m.authority[h]))
            if h in m.hardware.members:
                keys.add(("physical", m.hardware.members[h]))
            if h in samples:
                keys.add(("id", samples[h]["engine"]))
            groups[h] = keys
        selected = groups[host].copy()
        while True:
            before = len(selected)
            for group in groups.values():
                if group & selected:
                    selected.update(group)
            if len(selected) == before:
                return sorted(h for h, group in groups.items() if group & selected)

    def allowed(self, actor, host):
        if actor not in self.m.users:
            return False
        state = self.m.inventory.state
        allowed = state["policies"][actor]["pools"]
        return not allowed or any(host in state["pools"][pool] for pool in allowed)

    def visible(self, actor, admin):
        return [row for row in self.rows if admin or row["owner"] == actor]

    def transition(self, row, state, **fields):
        row.update(state=state, **fields)
        if row["owner"] in self.mail:
            row.setdefault("mail_pending", []).append(state)

    def outbox(self):
        """Publish to a private spool. No SMTP, user-selected recipients or network I/O."""
        directory = self.path.parent / "reservation-mail"
        changed = False
        for row in self.rows:
            for event in list(row.get("mail_pending", [])):
                address = self.mail.get(row["owner"])
                if not address:
                    continue
                try:
                    publish(directory, row, event, address)
                except OSError:
                    return changed
                row["mail_pending"].remove(event)
                changed = True
        return changed

    def binding(self, owner, ref, *, returning=False):
        check(isinstance(ref, dict) and set(ref) == {"run_key", "ticket", "identity"}
              and all(isinstance(v, str) and v for v in ref.values()), "Invalid task reference")
        job = self.m.jobs.get(ref["run_key"])
        if not job or job["owner"] != owner or job["ticket"] != ref["ticket"]:
            return None, None
        task = next((t for t in job["tasks"].values() if t.get("identity") == ref["identity"]), None)
        if not task or "gpu_result" in task:
            return job, None
        if task["state"] != "running" or "pending_finish" in task:
            # Only a pre-existing CPU request may span COMPLETE and FINISH.
            # A pending return cannot become inactive until collect verified it.
            if not returning or job.get("gpu_job") or not task.get("worker_released"):
                return job, None
            if task["state"] == "running" and task.get("pending_finish") == 0:
                return job, task
            if (task["state"] != "completed" or task.get("dispatch") != 0
                    or not task.get("transfer_sha256") or not task.get("run_id")):
                return job, None
        if job.get("gpu_job"):
            gpu = job.get("gpu", {})
            claim = self.m.gpu.claims().get(task.get("gpu_uuid"))
            if (not claim or claim["run_key"] != ref["run_key"] or claim["state"] != "running"
                    or gpu.get("uuid") != task["gpu_uuid"] or claim["machine"] != task["machine"]
                    or gpu.get("machine") != task["machine"]):
                return job, None
        elif not task.get("endpoint"):
            return job, None
        return job, task

    def check_target(self, job, task, ref, host):
        """Reject duplicate requests and circular waits across physical hosts."""
        source = task["machine"]
        arch = self.m.inventory.state["architectures"]
        check(arch[host] == arch[source] == job["arch"], "Incompatible performance host architecture", 409)
        start, goal = self.aliases(source)[0], self.aliases(host)[0]
        edges = {}
        for row in self.rows:
            if row["state"] not in LIVE or "task" not in row:
                continue
            check(row["task"] != ref, "Task already has a reservation request", 409)
            if row.get("inactive_since"):
                continue  # No live source slot, hence no circular wait.
            # Protocol 4 could only upgrade the assigned profile.
            origin = self.aliases(row.get("source_machine", row["machine"]))[0]
            target = self.aliases(row["machine"])[0]
            if origin == target:
                check(start != goal or start != origin, "Another task is upgrading this host", 409)
            elif row["state"] == "waiting":
                edges.setdefault(origin, set()).add(target)
        if start != goal:
            pending, seen = [goal], set()
            while pending:
                current = pending.pop()
                check(current != start, "Circular wait between performance hosts", 409)
                if current not in seen:
                    seen.add(current)
                    pending.extend(edges.get(current, ()))

    def task_ready(self, row, task, profiles, busy):
        ref = row["task"]
        if not task or "pending_finish" in task or self.m.jobs[ref["run_key"]]["state"] != "running":
            return False
        source = task["machine"]
        if source in profiles:
            return (not (profiles - {source}) & busy and
                    self.m.command("SOLE", source, ref["ticket"], ref["identity"]) == "SOLE")
        return (not profiles & busy and
                self.m.command("BORROW", source, ref["ticket"], ref["identity"], row["machine"]) == "IDLE")

    def change(self, route, body, actor, admin):
        if route == "reservations":
            required = {"operation", "machine", "wait_seconds", "duration_seconds", "reason"}
            check(required <= set(body) <= required | {"priority", "task", "alternatives", "keep_after_return"},
                  "Specify operation, machine, wait_seconds, duration_seconds and reason")
            check(type(body.get("keep_after_return", False)) is bool
                  and ("keep_after_return" not in body or "task" in body), "Expected a CPU task and boolean keep_after_return")
            key, host = name(body["operation"]), name(body["machine"])
            previous = next((r for r in self.rows if r["operation"] == key), None)
            if previous:
                original = previous.get("request", {k: previous[k] for k in required})
                check(actor == previous["owner"] and canonical(original) == canonical(body),
                      "Reservation operation already used", 409)
                return previous
            others = body.get("alternatives", [])
            check(isinstance(others, list) and len(others) <= len(self.enabled), "Invalid alternatives")
            hosts = [host] + [name(h) for h in others]
            check(len(set(hosts)) == len(hosts), "Duplicate host")
            check(all(h in self.enabled and self.allowed(actor, h) for h in hosts), "Performance host unavailable", 403)
            check(isinstance(body["reason"], str) and body["reason"].strip() and len(body["reason"]) <= 240
                  and body["reason"].isprintable()
                  and all(type(body[k]) is int and 1 <= body[k] <= 86400
                          for k in ("wait_seconds", "duration_seconds")), "Use a reason and 1–86400 seconds")
            check(any(self.ready(h) for h in hosts), "Enable a healthy machine with a valid grant first", 409)
            policy = self.m.inventory.state["policies"][actor]
            ceiling = policy.get("max_priority", 2)
            priority = body.get("priority", policy.get("priority", 2))
            if "task" in body:
                check("priority" not in body and not others, "Task locks inherit job priority and require one host")
                job, task = self.binding(actor, body["task"])
                check(task and job["state"] == "running" and not job.get("cancel_requested"),
                      "Expected an owned, running CPU or GPU assignment", 409)
                check(not body.get("keep_after_return") or not job.get("gpu_job"),
                      "Only CPU tasks can keep reservations after return")
                self.check_target(job, task, body["task"], host)
                priority = min(job["priority"], ceiling)
            check(type(priority) is int and 0 <= priority <= ceiling, "Priority exceeds user policy", 403)
            now = time.time()
            row = dict(body, owner=actor, state="waiting", requested=now, deadline=now + body["wait_seconds"],
                       request=body, priority=priority, profiles=self.aliases(host))
            if "task" in body:
                row["source_machine"] = task["machine"]
                if job.get("gpu_job"):
                    row["gpu_uuid"] = task["gpu_uuid"]
            self.rows.append(row)
        else:
            parts = route.split("/")
            check(len(parts) == 3 and parts[2] == "release" and body == {}, "Invalid reservation release")
            row = next((r for r in self.rows if r["operation"] == parts[1]), None)
            check(row and (admin or row["owner"] == actor), "Unknown reservation", 404)
            if row["state"] not in LIVE:
                return row
            self.transition(row, "released", ended=time.time(), released_by=actor)
        save(self.path, self.rows)
        self.tick(force=True)
        return row

    def cancel_retained(self, job):
        """A late cancel can withdraw a benchmark without changing the CPU verdict."""
        changed = False
        for row in self.rows:
            if (row["state"] in LIVE and row.get("keep_after_return")
                    and row["task"]["ticket"] == job["ticket"] and row["task"]["run_key"] == job["run_key"]
                    and row["owner"] == job["owner"]):
                self.transition(row, "released" if row["state"] == "active" else "cancelled", ended=time.time())
                changed = True
        if changed:
            save(self.path, self.rows)
            self.tick(force=True)

    def ready(self, host):
        m = self.m
        state = m.inventory.state
        grant = state["grants"].get(host)
        return (m.inventory.healthy_until > time.time() and state["machines"].get(host) == "enabled"
                and grant and (not grant["expires"] or grant["expires"] > time.time())
                and host not in m.inventory.unavailable
                and not m.fleet.hosts.blocked(host) and host not in m.fleet.faults)

    def queue(self, now):
        """Expire leases, reconcile task ownership and rank waiting requests."""
        state = self.m.inventory.state
        changed = False
        queue = []
        for row in self.rows:
            if row["state"] not in LIVE:
                continue
            active = row["state"] == "active"
            if now >= row["expires" if active else "deadline"]:
                self.transition(row, "expired" if active else "timed_out", ended=now)
                changed = True
                continue
            owner = row["owner"]
            task = None
            if "task" in row:
                job, task = self.binding(owner, row["task"], returning=row.get("keep_after_return", False))
                if task and (task["machine"] != row.get("source_machine", row["machine"])
                             or task.get("gpu_uuid") != row.get("gpu_uuid")):
                    task = None
                # Keep the fence while a detached assignment is reconciled.
                if not job or job["state"] != "unknown":
                    returned = task and task["state"] == "completed"
                    valid_states = ("running", "queued", "completed") if returned else ("running",)
                    if (not task or job.get("cancel_requested") or job["state"] not in valid_states
                            or (row.get("inactive_since") and not returned)):
                        self.transition(row, "released" if active else "cancelled", ended=now)
                        changed = True
                        continue
                    if returned and "inactive_since" not in row:
                        # FINISH has released the Java slot. Retain only the
                        # benchmark request, with its original deadline.
                        row["inactive_since"] = now
                        changed = True
                if row.get("inactive_since"):
                    task = None
            hosts = [row["machine"]]
            if not active:
                hosts = [h for h in [row.get("request", row)["machine"], *row.get("alternatives", [])]
                         if h in self.enabled and self.allowed(owner, h)]
                if not hosts:
                    self.transition(row, "cancelled", ended=now)
                    changed = True
                    continue
                ceiling = state["policies"][owner].get("max_priority", 2)
                if row.get("priority", 2) > ceiling:
                    row["priority"] = ceiling
                    changed = True
            # Only a current occupant can drain its own slot. Never preempt an
            # active lease. Python's stable sort retains FIFO within each rank.
            upgrade = task and not parked(task) and task["machine"] in self.aliases(row["machine"])
            queue.append(((not active, not upgrade, -row.get("priority", 2)), row, hosts, task))

        queue.sort(key=lambda entry: entry[0])
        return queue, changed

    def tick(self, force=False):
        now = time.time()
        if not force and now < self.next_check:
            return
        self.next_check = now + .5
        state = self.m.inventory.state
        heads, held, blocked = [], set(), set()
        devices = self.m.gpu.claims()
        claims = devices.values()
        queue, changed = self.queue(now)
        occupants = [t for j in self.m.jobs.values() for t in j["tasks"].values() if t["state"] == "running" and not parked(t)]
        occupied = {t.get("machine") for t in occupants} | {c["machine"] for c in claims}
        for _, row, hosts, task in queue:
            active = row["state"] == "active"
            options = [(h, set(self.aliases(h))) for h in hosts]
            if active:
                options[0][1].update(row["profiles"])
            else:
                options = [(h, group) for h, group in options if not group & blocked]
                if not options:
                    continue
                options.sort(key=lambda pair: (not self.ready(pair[0]), bool(pair[1] & occupied)))
            host, profiles = options[0]
            if host != row["machine"] or profiles != set(row["profiles"]):
                row.update(machine=host, profiles=sorted(profiles))
                changed = True
            blocked.update(profiles)
            # Allow earlier GPU claims to acquire a CPU slot and drain first.
            if not active and any(c["machine"] in profiles and c["state"] == "queued" for c in claims):
                continue
            held.update(profiles & state["machines"].keys())
            if not active:
                heads.append((row, profiles, task))
        self.blocked = blocked
        busy = set()
        if heads or held != self.held:
            result = self.m.command("HOLD", *sorted(held))
            check(result.startswith("HELD%"), "Exclusive admission not confirmed", 503)
            busy.update(result.partition("%")[2].split(","))
            self.held = held
        for row, profiles, task in heads:
            host = row["machine"]
            if not self.ready(host):
                continue
            # Only the bound task's existing GPU claim may remain. A second
            # board on the same machine still prevents whole-host exclusion.
            if any(c["machine"] in profiles and uuid != row.get("gpu_uuid")
                   for uuid, c in devices.items()):
                continue
            if any(t is not task and t.get("machine") in profiles for t in occupants):
                continue
            if "task" in row and not row.get("inactive_since"):
                if not self.task_ready(row, task, profiles, busy):
                    continue
            elif profiles & busy:
                continue
            expiry = now + row["duration_seconds"]
            grant_end = state["grants"][host]["expires"]
            self.transition(row, "active", started=now, expires=min(expiry, grant_end or expiry))
            changed = True
        if changed:
            save(self.path, self.rows)
        if self.mail and self.outbox():
            save(self.path, self.rows)
