"""Versioned local dTM inventory. Only Java admits work to a grant."""
from copy import deepcopy
from hashlib import sha256
import json
import re
import time
from xml.etree import ElementTree

from .api import APIError
from .store import atomic_write, canonical


def check(condition, message, status=400):
    if not condition:
        raise APIError(status, "dtm_pool", message)


def name(value):
    check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", value)
          and value not in {"Performance", "null"}, "Expected an ordinary pool or worker name")
    return value


def bootstrap(xml):
    """Import only explicit local Docker profiles. Ignore all site command and transport fields."""
    try:
        tree = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid managed site XML") from exc
    check(tree.tag == "dTM", "Expected a dTM site inventory")
    profiles, pools = {}, {}
    for machine in tree.findall("machine"):
        host = name(machine.findtext("host"))
        cpus = int(machine.findtext("cpus", "0"))
        check(host not in profiles and 1 <= cpus <= 64 and machine.findtext("os") == "Linux"
              and machine.findtext("arch") == "aarch64" and "native" in [item.text for item in machine.findall("service")],
              "Require unique Linux aarch64 workers with native service and 1–64 CPUs")
        profiles[host] = cpus
    for pool in tree.findall("pool"):
        key = name(pool.findtext("name"))
        hosts = [name(item.text) for item in pool.findall("host")]
        check(key not in pools and len(hosts) == len(set(hosts)) and set(hosts) <= profiles.keys(),
              "Invalid pool or membership")
        pools[key] = hosts
    check(sum(profiles.values()) <= 64, "Local managed workers support up to 64 total slots")
    protected = sorted({"Default", *(user.findtext("mpool", "Default") for user in tree.findall("user"))})
    check(profiles and set(protected) <= pools.keys(), "Declare all default pools")
    return {"site": sha256(xml).hexdigest(), "revision": 0, "profiles": profiles, "pools": pools,
            "protected": protected, "machines": {host: "disabled" for host in profiles},
            "grants": {}, "audit": {}}


def save(path, value):
    atomic_write(path, canonical(value), mode=0o600)


class Inventory:
    def __init__(self, root, command, fleet=None):
        self.fleet = fleet
        self.command = command
        self.path = root / "inventory.json"
        initial = bootstrap((root / "site.xml").read_bytes())
        self.state = json.loads(self.path.read_bytes()) if self.path.exists() else initial
        check(self.state["site"] == initial["site"], "Site XML changed. Reconcile the inventory before restart.", 409)
        self.applied = -1
        self.healthy_until = self.sample = 0
        self.apply()

    def apply(self):
        state = self.state
        if self.fleet:
            self.fleet.reconcile(state)
        fields = []
        for host, mode in state["machines"].items():
            pools = ",".join(key for key, members in state["pools"].items() if host in members)
            grant = state["grants"].get(host, {})
            slots = grant.get("slots", 0) if mode == "enabled" else 0
            if self.fleet and host in self.fleet.faults:
                slots = 0
            fields.append(f"{host}:{state['profiles'][host]}:{slots}:{grant.get('expires', 0)}:{pools}:{grant.get('generation', 0)}")
        rev = state["revision"]
        check(self.command("APPLY", rev, ",".join(state["pools"]), *fields) == f"APPLIED%{rev}",
              "Java did not acknowledge the inventory", 503)
        self.applied = rev
        save(self.path, state)

    def change(self, route, body, actor, busy, referenced):
        key = name(body.get("operation"))
        state = self.state
        digest = sha256(canonical([actor, route, body])).hexdigest()
        previous = state["audit"].get(key)
        if previous:
            check(previous["digest"] == digest, "Operation ID already used with other parameters", 409)
            if self.applied != state["revision"] and previous["revision"] == state["revision"]:
                self.apply()
            return previous
        check(self.applied == state["revision"] and type(body.get("revision")) is int
              and body["revision"] == state["revision"], f"Expected revision {state['revision']}", 409)
        reason = body.get("reason")
        check(isinstance(reason, str) and 0 < len(reason.strip()) <= 240, "Provide a change reason")
        data = {k: v for k, v in body.items() if k not in {"operation", "revision", "reason"}}
        updated = deepcopy(state)
        pools, machines, grants = (updated[k] for k in ("pools", "machines", "grants"))
        parts = route.split("/")
        target = name(parts[1]) if len(parts) > 1 else None
        now = int(time.time())

        def take(field):
            check(field in data, "Missing " + field)
            return data.pop(field)

        if route == "pools":
            target = name(take("pool"))
            check(target not in pools, "Pool already exists", 409)
            pools[target] = []
        elif parts[0] == "pools" and target in pools:
            if parts[2:] == ["delete"]:
                check(not pools[target] and target not in updated["protected"] and target not in referenced,
                      "Pool is nonempty or referenced", 409)
                del pools[target]
            else:
                host = name(take("machine"))
                check(host in machines, "Unknown machine")
                if parts[2:] == ["members"]:
                    check(host not in pools[target], "Duplicate membership", 409)
                    pools[target].append(host)
                else:
                    check(parts[2:] == ["members", "remove"] and host in pools[target], "Unknown membership")
                    pools[target].remove(host)
        elif route == "machines":
            host = name(take("machine"))
            check(host in updated["profiles"] and host not in machines, "Choose an unregistered XML profile")
            machines[host] = "disabled"
        elif parts[0] == "machines" and target in machines and len(parts) == 3:
            action = parts[2]
            if action == "remove":
                check(machines[target] == "disabled" and target not in busy and target not in grants,
                      "Disable, drain and revoke the grant first", 409)
                for members in pools.values():
                    if target in members:
                        members.remove(target)
                del machines[target]
            else:
                check(action in {"enable", "disable", "drain"}, "Unknown machine operation")
                check(action != "enable" or self.healthy_until > now, "Worker probe unavailable", 409)
                machines[target] = {"enable": "enabled", "disable": "disabled", "drain": "draining"}[action]
        elif parts[0] == "capacity-grants":
            host = name(take("machine")) if route == "capacity-grants" else target
            check(host in machines, "Unknown machine")
            if route == "capacity-grants":
                check(host not in grants, "Machine already has a grant", 409)
            else:
                check(host in grants and parts[2:] in (["renew"], ["revoke"]), "Unknown grant operation")
            if parts[2:] == ["revoke"]:
                del grants[host]
            else:
                slots, expires = take("slots"), take("expires")
                check(type(slots) is int and 1 <= slots <= updated["profiles"][host], "Invalid slot count")
                check(type(expires) is int and (expires == 0 or now < expires <= 253402300799),
                      "Use a future Unix timestamp or zero for permanent capacity")
                grants[host] = {"slots": slots, "expires": expires, "generation": state["revision"] + 1}
        else:
            raise APIError(404, "dtm_unknown", "Unknown pool operation")
        check(not data, "Unexpected operation fields")
        updated["revision"] += 1
        receipt = {"revision": updated["revision"], "actor": actor, "route": route, "time": now,
                   "digest": digest, "request": body}
        updated["audit"][key] = receipt
        # Write ahead. Only the matching retry can acknowledge an uncertain apply.
        save(self.path, updated)
        self.state = updated
        self.apply()
        return receipt

    def snapshot(self, busy):
        state = self.state
        now = time.time()
        machines = {}
        for host, mode in state["machines"].items():
            grant = state["grants"].get(host, {})
            active = busy.count(host)
            slots = grant.get("slots", 0)
            reason = (mode if mode != "enabled" else "stale health" if self.healthy_until <= now
                      else "no grant" if not grant else "expired" if 0 < grant["expires"] <= now
                      else "busy" if active >= slots else "ready")
            if not any(host in members for members in state["pools"].values()):
                reason = "no membership"
            if self.fleet and host in self.fleet.faults:
                reason = "worker unavailable"
            machines[host] = {"mode": mode, "status": reason, "active": active,
                              "available": slots - active if reason == "ready" else 0}
            if self.fleet:
                machines[host]["containers"] = [e.id for e in self.fleet.idle[host]] + [
                    e.id for e in self.fleet.active.values() if e.machine == host]
        return {**{key: state[key] for key in ("revision", "profiles", "pools", "grants")},
                "machines": machines, "applied": self.applied, "sample": self.sample,
                "recent": sorted(state["audit"].values(), key=lambda r: -r["revision"])[:10]}
