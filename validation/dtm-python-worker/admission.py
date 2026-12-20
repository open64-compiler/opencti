"""Exercise Java admission without a Docker engine inside the scheduler."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time


def verify(process):
    def command(*fields):
        process.stdin.write("%".join(map(str, fields)) + "\n")
        process.stdin.flush()
        response = process.stdout.readline().strip()
        assert response and not response.startswith("FAIL"), response
        return response

    def submit(owner, key, pools, priority=2, arch="aarch64"):
        group = command("OPENGRP", owner, priority, pools, "Linux", arch, "null", 0,
                        "log", "native", "None", key, key, 1).split("%")[1]
        identity = group + ":1:Regression/one"
        assert command("RUN", key, 1, "Regression/one") == "ACCEPT%" + identity
        assert command("CLSGRP", key) == "GRPQUEUED%" + group
        return identity

    pending = []

    def expect(event):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if not pending:
                pending.extend(filter(None, command("POLL").removeprefix("EVENTS%").split("|")))
            if pending:
                assert pending[0] == event, (pending, event)
                pending.pop(0)
                return
            time.sleep(.05)
        raise AssertionError(event)

    def blocked():
        time.sleep(.3)
        assert not pending and command("POLL") == "EVENTS%"

    now = int(time.time())
    pools = "Default,Other,Fallback"
    a, b = "a:1:1:0:Default,Other:1", "b:1:1:0:Fallback:1"
    command("APPLY", 1, pools, a, b)
    assert command("DRAINED", "a") == "BUSY"
    command("HEALTH", now - 10)
    first = submit("user-a", "first", "Default")
    blocked()
    command("HEALTH", now + 100)
    expect(f"START%first%{first}%a:1")
    command("APPLY", 1, pools, "a:1:0:0:Default,Other:1", b)
    assert command("DRAINED", "a") == "BUSY"
    second = submit("user-b", "second", "Other")
    blocked()
    third = submit("user-c", "third", "Other/Fallback")
    expect(f"START%third%{third}%b:1")
    command("APPLY", 2, pools, f"a:1:1:{now-1}:Default,Other:2", b)
    command("COMPLETE", "first", first, 0)
    expect(f"FINISH%first%{first}%0")
    blocked()
    command("APPLY", 2, pools, "a:1:0:0:Default,Other:2", b)
    assert command("DRAINED", "a") == "DRAINED"
    command("APPLY", 3, pools, "a:1:1:0:Default,Other:3", b)
    expect(f"START%second%{second}%a:3")
    command("COMPLETE", "second", second, -1)
    expect(f"FINISH%second%{second}%-1")
    command("COMPLETE", "third", third, 0)
    expect(f"FINISH%third%{third}%0")
    fourth = submit("user-b", "fourth", "Default")
    expect(f"START%fourth%{fourth}%a:3")
    command("COMPLETE", "fourth", fourth, 0)
    expect(f"FINISH%fourth%{fourth}%0")
    assert command("VERSION") == "MANAGED%6"
    command("APPLY", 4, pools, a + ":96:1", b)
    urgent = submit("release", "urgent", "Default", 9000)
    blocked()
    command("LIMIT", "alice", 1)
    ordinary = submit("alice", "ordinary", "Default", 2)
    preferred = submit("alice", "preferred", "Default", 20)
    other = submit("bob", "other", "Default", 1)
    command("APPLY", 5, pools, a + f":95:{now+100}", b)
    for key, ident in [("urgent", urgent), ("preferred", preferred), ("other", other), ("ordinary", ordinary)]:
        expect(f"START%{key}%{ident}%a:1")
        command("COMPLETE", key, ident, 0)
        expect(f"FINISH%{key}%{ident}%0")
    # One owner cannot occupy a second slot through another group or pool.
    command("APPLY", 6, pools, a + f":20:{now+100}", "b:1:1:0:Default:1:90:" + str(now+100))
    one = submit("alice", "one", "Default")
    expect(f"START%one%{one}%b:1")
    two = submit("alice", "two", "Default")
    blocked()
    command("LIMIT", "alice", 2)
    expect(f"START%two%{two}%a:1")
    for key, ident in [("one", one), ("two", two)]:
        command("COMPLETE", key, ident, 0)
        expect(f"FINISH%{key}%{ident}%0")
    # A fully idle RISC-V host must never receive an x86-64 unit.
    for revision, selection in [(7, "Default"), (8, "Other/Default")]:
        command("APPLY", revision, pools, f"rv:8:8:0:Default,Other:7:100:{now+100}:riscv64",
                f"x86:4:1:0:Default:7:20:{now+100}:x86_64")
        key = "target" + str(revision)
        ident = submit("alice", key, selection, arch="x86_64")
        expect(f"START%{key}%{ident}%x86:7")
        command("COMPLETE", key, ident, 0)
        expect(f"FINISH%{key}%{ident}%0")
    assert command("HOLD", "x86") == "HELD%"
    queued = submit("alice", "held", "Default", arch="x86_64")
    blocked()
    assert command("HOLD") == "HELD%"
    expect(f"START%held%{queued}%x86:7")
    assert command("SOLE", "x86", "held", queued) == "BUSY"
    assert command("HOLD", "x86") == "HELD%x86"
    assert command("SOLE", "x86", "held", queued) == "SOLE"
    assert command("SOLE", "x86", "another", queued) == "BUSY"
    assert command("SOLE", "x86", "held", queued + "other") == "BUSY"
    command("COMPLETE", "held", queued, 0)
    expect(f"FINISH%held%{queued}%0")
    assert command("SOLE", "x86", "held", queued) == "BUSY"
    print("Passed atomic exclusive hold, task identity and busy detection")
    print("Passed x86-64 vs RISC-V architecture filtering and compatible fallback")

    # Each supported architecture must receive its own units even when a
    # different architecture has more idle capacity. The x86 unit waiting
    # in a fallback pool must remain queued until an x86 worker is free.
    assert command("HOLD") == "HELD%"
    command("APPLY", 9, pools, f"x86:1:1:0:Default:9:20:{now+100}:x86_64",
            f"arm:1:1:0:Default,Other:9:90:{now+100}:aarch64",
            f"rv:1:1:0:Default,Other:9:100:{now+100}:riscv64")
    running = {}
    for host, arch in [("x86", "x86_64"), ("arm", "aarch64"), ("rv", "riscv64")]:
        ident = submit("owner-" + host, "mixed-" + host, "Default", arch=arch)
        running[host] = ident
        expect(f"START%mixed-{host}%{ident}%{host}:9")
    queued = submit("owner-next", "mixed-queued", "Other/Default", arch="x86_64")
    blocked()
    for host in ("arm", "rv"):
        ident = running[host]
        command("COMPLETE", "mixed-" + host, ident, 0)
        expect(f"FINISH%mixed-{host}%{ident}%0")
    blocked()
    command("COMPLETE", "mixed-x86", running["x86"], 0)
    expect(f"FINISH%mixed-x86%{running['x86']}%0")
    expect(f"START%mixed-queued%{queued}%x86:9")
    command("COMPLETE", "mixed-queued", queued, 0)
    expect(f"FINISH%mixed-queued%{queued}%0")
    command("APPLY", 10, pools, f"x86:4:2:0:Default:10:90:{now+100}:x86_64")
    left = submit("left", "left", "Default", arch="x86_64")
    expect(f"START%left%{left}%x86:10")
    right = submit("right", "right", "Default", arch="x86_64")
    expect(f"START%right%{right}%x86:10")
    assert command("HOLD", "x86") == "HELD%x86"
    assert command("SOLE", "x86", "left", left) == "BUSY"
    command("COMPLETE", "right", right, 0)
    expect(f"FINISH%right%{right}%0")
    assert command("SOLE", "x86", "left", left) == "SOLE"
    command("COMPLETE", "left", left, 0)
    expect(f"FINISH%left%{left}%0")
    assert command("HOLD") == "HELD%"
    command("APPLY", 11, pools, f"src:4:2:0:Default:11:95:{now+100}:x86_64",
            f"bench:4:1:0:Other:11:90:{now+100}:x86_64", f"rv:8:8:0:Fallback:11:90:{now+100}:riscv64")
    owner = submit("tester", "src", "Default", arch="x86_64")
    expect(f"START%src%{owner}%src:11")
    other = submit("peer", "peer", "Other", arch="x86_64")
    expect(f"START%peer%{other}%bench:11")
    assert command("HOLD", "bench", "rv") == "HELD%bench"
    assert command("BORROW", "src", "src", owner, "bench") == "BUSY"
    command("COMPLETE", "peer", other, 0)
    expect(f"FINISH%peer%{other}%0")
    assert command("BORROW", "src", "src", owner, "rv") == "BUSY"
    assert command("BORROW", "src", "wrong", owner, "bench") == "BUSY"
    assert command("BORROW", "src", "src", owner, "bench") == "IDLE"
    waiting = submit("peer", "waiting", "Other", arch="x86_64")
    blocked()
    command("COMPLETE", "src", owner, 0)
    expect(f"FINISH%src%{owner}%0")
    assert command("BORROW", "src", "src", owner, "bench") == "BUSY"
    assert command("HOLD") == "HELD%"
    expect(f"START%waiting%{waiting}%bench:11")
    command("COMPLETE", "waiting", waiting, 0)
    expect(f"FINISH%waiting%{waiting}%0")
    command("APPLY", 12, pools, a, b)
    ident = submit("owner", "yield", "Default")
    expect(f"START%yield%{ident}%a:1")
    assert command("PAUSE", "a", "wrong", ident) == "UNKNOWN"
    assert command("PAUSE", "b", "yield", ident) == "UNKNOWN"
    assert command("PAUSE", "a", "yield", ident) == "PAUSED"
    assert command("PAUSE", "a", "yield", ident) == "PAUSED"
    second = submit("other", "slot", "Default")
    expect(f"START%slot%{second}%a:1")
    assert command("RESUME", "a", "yield", ident) == "BUSY"
    assert command("PAUSE", "a", "slot", second) == "BUSY"
    command("COMPLETE", "slot", second, 0)
    expect(f"FINISH%slot%{second}%0")
    assert command("HOLD", "a") == "HELD%"
    assert command("SOLE", "a", "yield", ident) == "SOLE"
    assert command("RESUME", "a", "yield", ident) == "BUSY"
    command("HOLD")
    for revision, spec in enumerate(["a:1:0:0:Default:2", "a:1:1:0:Other:3", a+":95:1"], 13):
        command("APPLY", revision, pools, spec, b)
        assert command("DRAINED", "a", "removed") == "BUSY"
        assert command("RESUME", "a", "yield", ident) == "BUSY"
    command("APPLY", 16, pools, a, b)
    assert command("RESUME", "a", "yield", ident) == "ACTIVE"
    assert command("RESUME", "a", "yield", ident) == "ACTIVE"
    blocked()
    command("COMPLETE", "yield", ident, 0)
    expect(f"FINISH%yield%{ident}%0")
    assert command("RESUME", "a", "yield", ident) == "UNKNOWN"
    print("Passed inactive assignment, slot reuse, identity, membership, grant, hold and freshness checks")
    print("Passed cross-host assignment, architecture and target exclusion")
    print("Passed competing task exclusion until the second slot drained")
    print("Passed x86-64, ARM64 and RISC-V placement, queueing and compatible fallback")
    print("Passed per-host freshness, idle ordering, priority, owner rotation and per-user concurrency")
    print("Passed stale health, concurrent users, shared capacity, fallback, expiry and lost-worker accounting")


if __name__ == "__main__":
    with TemporaryDirectory() as classes:
        root = Path(__file__).resolve().parents[2]
        subprocess.run(["javac", "-d", classes, *sorted((root / "dtm/src").glob("*.java"))], check=True)
        with subprocess.Popen(["java", "-cp", classes, "ManagedPool"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as java:
            try:
                verify(java)
            finally:
                java.stdin.close()
                java.wait(timeout=5)
