"""Versioned local dTM inventory. Only Java admits work to a grant."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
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


MAX_SLOTS = 1024


def worker_limit(cores, percent):
    # Each slot runs one unit. Preserve a usable single-core machine.
    return min(MAX_SLOTS, max(1, cores * percent // 100))


def worker_limits(state, samples, percent):
    """Reserve each grant once, even when several profiles use one engine."""
    now = time.time()
    limits = {}
    for host in state["machines"]:
        sample = samples.get(host)
        if not sample or sample["at"] + 30 <= now:
            limits[host] = 0
            continue
        cores = min(sample["cores"], sample.get("host_cores", sample["cores"]))
        reserved = sum(g["slots"] for h, g in state["grants"].items()
                       if h != host and (not g["expires"] or g["expires"] > now)
                       and samples.get(h, {}).get("engine") == sample["engine"])
        limits[host] = max(0, worker_limit(cores, percent) - reserved)
    return limits


def host_authority(config, profiles, *, shared=None):
    """Read the same scheduler assignments and shared aliases as Classic PoolAdmin."""
    if "host_authority_file" not in config:
        return {}
    path = config["host_authority_file"]
    check(isinstance(path, str) and Path(path).is_absolute() and Path(path).is_file(),
          "Expected absolute host authority file")
    owners = {}
    for line in Path(path).read_text(encoding="ascii").splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        check(len(fields) >= 2 and fields[0] in ("classic", "managed", "shared"), "Expected scheduler and host aliases")
        for host in fields[1:]:
            check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,252}", host), "Invalid host alias")
            alias = host.rstrip(".").lower()
            check(alias not in owners, f"Duplicate host authority alias: {alias}")
            owners[alias] = (fields[0], fields[1].rstrip(".").lower())
    groups = {}
    for host in profiles:
        scheduler, group = owners.get(host.rstrip(".").lower(), (None, None))
        check(scheduler in ("managed", "shared"), f"Host not assigned to managed dTM: {host}")
        for key in ("linux_hosts", "ssh_hosts"):
            targets = config.get(key, {})
            check(isinstance(targets, dict) and isinstance(targets.get(host, {}), dict), "Invalid host configuration")
            ssh = targets.get(host, {}).get("ssh")
            if ssh is not None:
                check(isinstance(ssh, str) and owners.get(ssh.rsplit("@", 1)[-1].rstrip(".").lower()) == (scheduler, group),
                      f"Declare the SSH alias alongside its managed profile: {host}")
        if scheduler == "shared":
            check(shared is not None, "Shared hosts require claim coordination")
            shared[host] = group
        groups[host] = group
    return groups


def bootstrap(xml, arch="aarch64"):
    """Import explicit Docker profiles. Ignore all site command and transport fields."""
    try:
        tree = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid managed site XML") from exc
    check(tree.tag == "dTM", "Expected a dTM site inventory")
    profiles, pools, architectures = {}, {}, {}
    allowed = {arch} if isinstance(arch, str) else set(arch)
    for machine in tree.findall("machine"):
        host = name(machine.findtext("host"))
        cpus = int(machine.findtext("cpus", "0"))
        check(host not in profiles and 1 <= cpus <= 1024 and machine.findtext("os") == "Linux"
              and machine.findtext("arch") in allowed and "native" in [item.text for item in machine.findall("service")],
              f"Require unique Linux {arch} workers with native service and 1–1024 CPUs")
        profiles[host] = cpus
        architectures[host] = machine.findtext("arch")
    for pool in tree.findall("pool"):
        key = pool.findtext("name")
        if key != "Performance":
            name(key)
        hosts = [name(item.text) for item in pool.findall("host")]
        check(key not in pools and len(hosts) == len(set(hosts)) and set(hosts) <= profiles.keys(),
              "Invalid pool or membership")
        pools[key] = hosts
    # Exclusive hosts are never selectable as an ordinary scheduling pool.
    performance = pools.pop("Performance", [])
    protected = sorted({"Default", *(user.findtext("mpool", "Default") for user in tree.findall("user"))})
    check(profiles and set(protected) <= pools.keys(), "Declare all default pools")
    return {"site": sha256(xml).hexdigest(), "revision": 0, "profiles": profiles, "architectures": architectures, "pools": pools,
            "performance": performance, "protected": protected, "machines": {host: "disabled" for host in profiles},
            "grants": {}, "audit": {}}


def save(path, value):
    atomic_write(path, canonical(value), mode=0o600)


def credentials(config):
    extra = config.get("clients", [])
    check(isinstance(extra, list), "Invalid client list")
    users = {}
    for role, account in [("admin", config.get("admin")), ("client", config.get("client")),
                          *(("client", a) for a in extra)]:
        check(isinstance(account, dict) and set(account) == {"actor", "token"}, "Invalid account")
        actor, token = name(account["actor"]), account["token"]
        check(isinstance(token, str) and re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", token)
              and actor not in users and token not in [u[1] for u in users.values()],
              "Use distinct actors and credentials")
        users[actor] = (role, token)
    return users


def policy(data, pools):
    check(set(data) == {"priority", "max_priority", "slots", "pools", "default_pool"}, "Incomplete user policy")
    check(all(type(data[k]) is int for k in ("priority", "max_priority", "slots"))
          and 0 <= data["priority"] <= data["max_priority"] <= 9999 and 1 <= data["slots"] <= MAX_SLOTS,
          "Invalid user priority, ceiling or slot limit")
    allowed = data["pools"]
    check(isinstance(allowed, list) and all(name(p) in pools for p in allowed)
          and len(set(allowed)) == len(allowed) and data["default_pool"] in pools
          and (not allowed or data["default_pool"] in allowed), "Invalid permitted or default pool")
    return data


class Inventory:
    def __init__(self, root, command, fleet=None, actors=(), arch="aarch64", capacity_percent=80, claims=None):
        check(type(capacity_percent) is int and 1 <= capacity_percent <= 100, "Invalid capacity_percent")
        self.claims = claims
        self.unavailable = set()
        self.percent = capacity_percent
        self.arch = arch
        self.fleet = fleet
        self.command = command
        self.path = root / "inventory.json"
        xml = (root / "site.xml").read_bytes()
        initial = bootstrap(xml, arch)
        self.state = json.loads(self.path.read_bytes()) if self.path.exists() else initial
        check(self.state["site"] == initial["site"], "Site XML changed. Reconcile the inventory before restart.", 409)
        self.state["architectures"] = initial["architectures"]
        self.actors = set(actors)
        users = {user.findtext("name"): user for user in ElementTree.fromstring(xml).findall("user")}
        policies = self.state.setdefault("policies", {})
        for actor in actors:
            user = users.get(actor)
            priority = int(user.findtext("priority", "2")) if user is not None else 2
            default = user.findtext("mpool", "Default") if user is not None else "Default"
            policy(policies.setdefault(actor, {"priority": priority, "max_priority": priority, "slots": MAX_SLOTS,
                                               "pools": [], "default_pool": default}), self.state["pools"])
        if fleet:
            fleet.hosts.probe(self.state)
        self.applied = -1
        self.healthy_until = self.sample = 0
        self.apply()

    def apply(self):
        state = self.state
        if self.fleet:
            self.limits = worker_limits(state, self.fleet.hosts.samples, self.percent)
            limits = self.limits
            if self.claims:
                self.unavailable = self.claims.prepare(state, self.fleet.hosts.samples)
                limits = {h: 0 if h in self.unavailable else n for h, n in limits.items()}
            self.fleet.reconcile(state, limits)
        else:
            self.limits = {h: worker_limit(n, self.percent) for h, n in state["profiles"].items()}
        fields = []
        for host, mode in state["machines"].items():
            pools = ",".join(key for key, members in state["pools"].items() if host in members)
            grant = state["grants"].get(host, {})
            slots = min(grant.get("slots", 0), self.limits[host]) if mode == "enabled" else 0
            cores = state["profiles"][host]
            sample = ""
            if self.fleet:
                hosts = self.fleet.hosts
                if host in self.unavailable or host in self.fleet.faults or hosts.blocked(host):
                    slots = 0
                metrics = hosts.samples.get(host, {})
                cores = metrics.get("cores", 1)
                sample = f":{metrics.get('idle', 0)}:{metrics.get('at', 0) + 30}:{state['architectures'][host]}"
            fields.append(f"{host}:{cores}:{slots}:{grant.get('expires', 0)}:{pools}:{grant.get('generation', 0)}{sample}")
        for actor in sorted(self.actors):
            check(self.command("LIMIT", actor, state["policies"][actor]["slots"]) == "OK", "User limit rejected")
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

        if parts[0] == "policies" and len(parts) == 2:
            check(target in self.actors, "Unknown pool actor")
            updated["policies"][target] = policy(data.copy(), pools)
            data.clear()
        elif route == "pools":
            target = name(take("pool"))
            check(target not in pools, "Pool already exists", 409)
            pools[target] = []
        elif parts[0] == "pools" and target in pools:
            if parts[2:] == ["delete"]:
                check(not pools[target] and target not in updated["protected"] and target not in referenced,
                      "Pool is nonempty or referenced", 409)
                check(not any(target == p["default_pool"] or target in p["pools"]
                              for p in updated["policies"].values()), "Pool referenced by user policy", 409)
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
                check(self.limits[host] and (not self.fleet or self.fleet.hosts.blocked(host) != "stale health"),
                      "No worker slots available. Check the core sample and other grants", 409)
                slots = data.pop("slots", self.limits[host]) if route == "capacity-grants" else take("slots")
                expires = take("expires")
                check(type(slots) is int and 1 <= slots <= self.limits[host],
                      f"Choose 1 to {self.limits[host]} worker slots ({self.percent}% core policy)")
                total = sum(g["slots"] for h, g in grants.items()
                            if h != host and (not g["expires"] or g["expires"] > now))
                check(total + slots <= MAX_SLOTS, f"At most {MAX_SLOTS} slots across active grants")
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
            slots = min(grant.get("slots", 0), self.limits[host])
            reason = (mode if mode != "enabled" else "stale health" if self.healthy_until <= now
                      else "no grant" if not grant else "expired" if 0 < grant["expires"] <= now
                      else "no core capacity" if not slots else "busy" if active >= slots else "ready")
            if not any(host in members for members in state["pools"].values()):
                reason = "no membership"
            if self.fleet and reason in ("ready", "busy"):
                reason = self.fleet.hosts.blocked(host) or reason
            if self.fleet and host in self.fleet.faults:
                reason = "worker unavailable"
            if host in self.unavailable and reason in ("ready", "busy"):
                reason = "waiting for host ownership"
            machines[host] = {"os": "Linux", "arch": state["architectures"][host], "service": "native",
                              "device_type": "cpu", "mode": mode, "status": reason, "active": active,
                              "available": slots - active if reason == "ready" else 0}
            if self.fleet:
                machines[host]["load"] = self.fleet.hosts.samples.get(host)
                machines[host]["processes"] = [e.pid for e in self.fleet.active.values()
                                               if e.machine == host and hasattr(e, "host")]
                machines[host]["containers"] = [e.id for e in self.fleet.idle[host]] + [
                    e.id for e in self.fleet.active.values() if e.machine == host and not hasattr(e, "host")]
        return {**{key: state[key] for key in ("revision", "profiles", "pools", "grants")},
                "capacity_percent": self.percent, "worker_limits": self.limits,
                "machines": machines, "applied": self.applied, "sample": self.sample,
                "recent": sorted(state["audit"].values(), key=lambda r: -r["revision"])[:10]}
