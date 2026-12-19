"""Durable FIFO exclusive machine leases. Java fences CPU admission under Pool.class."""
import json
import time

from .dtm_pools import check, name, save

LIVE = {"waiting", "active"}


class Reservations:
    def __init__(self, managed):
        self.m = managed
        self.path = managed.root / "reservations.json"
        self.rows = json.loads(self.path.read_bytes()) if self.path.exists() else []
        self.enabled = managed.config.get("performance_hosts", managed.inventory.state.get("performance", []))
        check(isinstance(self.enabled, list) and all(name(h) in managed.inventory.state["profiles"]
                                                    for h in self.enabled) and len(set(self.enabled)) == len(self.enabled),
              "Invalid or duplicate performance host")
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

    def change(self, route, body, actor, admin):
        if route == "reservations":
            check(set(body) == {"operation", "machine", "wait_seconds", "duration_seconds", "reason"},
                  "Specify operation, machine, wait_seconds, duration_seconds and reason")
            key, host = name(body["operation"]), name(body["machine"])
            previous = next((r for r in self.rows if r["operation"] == key), None)
            if previous:
                check(actor == previous["owner"] and all(previous[k] == v for k, v in body.items()),
                      "Reservation operation already used", 409)
                return previous
            check(host in self.enabled and self.allowed(actor, host), "Performance host unavailable", 403)
            check(isinstance(body["reason"], str) and 0 < len(body["reason"].strip()) <= 240
                  and all(type(body[k]) is int and 1 <= body[k] <= 86400
                          for k in ("wait_seconds", "duration_seconds")), "Use a reason and 1–86400 seconds")
            check(self.ready(host), "Enable a healthy machine with a valid grant first", 409)
            now = time.time()
            row = dict(body, owner=actor, state="waiting", requested=now, deadline=now + body["wait_seconds"],
                       profiles=self.aliases(host))
            self.rows.append(row)
        else:
            parts = route.split("/")
            check(len(parts) == 3 and parts[2] == "release" and body == {}, "Invalid reservation release")
            row = next((r for r in self.rows if r["operation"] == parts[1]), None)
            check(row and (admin or row["owner"] == actor), "Unknown reservation", 404)
            if row["state"] not in LIVE:
                return row
            row.update(state="released", ended=time.time(), released_by=actor)
        save(self.path, self.rows)
        self.tick(force=True)
        return row

    def ready(self, host):
        m = self.m
        state = m.inventory.state
        grant = state["grants"].get(host)
        return (m.inventory.healthy_until > time.time() and state["machines"].get(host) == "enabled"
                and grant and (not grant["expires"] or grant["expires"] > time.time())
                and not m.fleet.hosts.blocked(host) and host not in m.fleet.faults)

    def tick(self, force=False):
        now = time.time()
        if not force and now < self.next_check:
            return
        self.next_check = now + .5
        state = self.m.inventory.state
        heads, held, blocked = [], set(), set()
        changed = False
        claims = self.m.gpu.claims().values()
        for row in self.rows:
            if row["state"] not in LIVE:
                continue
            active = row["state"] == "active"
            if now >= row["expires" if active else "deadline"]:
                row.update(state="expired" if active else "timed_out", ended=now)
                changed = True
                continue
            host = row["machine"]
            profiles = set(row["profiles"]) | set(self.aliases(host))
            if not active and (host not in self.enabled or not self.allowed(row["owner"], host)):
                row.update(state="cancelled", ended=now)
                changed = True
                continue
            if profiles & blocked:
                continue
            blocked.update(profiles)
            # Let previously claimed GPU work acquire its CPU slot and drain first.
            if not active and any(c["machine"] in profiles and c["state"] == "queued" for c in claims):
                continue
            held.update(profiles & state["machines"].keys())
            if not active:
                heads.append((row, profiles))
        self.blocked = blocked
        busy = set()
        if heads or held != self.held:
            result = self.m.command("HOLD", *sorted(held))
            check(result.startswith("HELD%"), "Exclusive admission not confirmed", 503)
            busy.update(result.partition("%")[2].split(","))
            self.held = held
        for row, profiles in heads:
            host = row["machine"]
            if (not profiles & busy and self.ready(host) and self.allowed(row["owner"], host)
                    and not any(c["machine"] in profiles for c in claims)
                    and not any(t.get("machine") in profiles and t["state"] == "running"
                                for j in self.m.jobs.values() for t in j["tasks"].values())):
                expiry = now + row["duration_seconds"]
                grant_end = state["grants"][host]["expires"]
                row.update(state="active", started=now, expires=min(expiry, grant_end or expiry))
                changed = True
        if changed:
            save(self.path, self.rows)
