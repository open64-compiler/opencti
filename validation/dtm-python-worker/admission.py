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

    def submit(owner, key, pools):
        group = command("OPENGRP", owner, 2, pools, "Linux", "aarch64", "null", 0,
                        "log", "native", "None", key, key, 1).split("%")[1]
        identity = group + ":1:Regression/one"
        assert command("RUN", key, 1, "Regression/one") == "ACCEPT%" + identity
        assert command("CLSGRP", key) == "GRPQUEUED%" + group
        return identity

    def expect(event):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            line = command("POLL")
            if line != "EVENTS%":
                assert line == "EVENTS%" + event, line
                return
            time.sleep(.05)
        raise AssertionError(event)

    def blocked():
        time.sleep(.3)
        assert command("POLL") == "EVENTS%"

    now = int(time.time())
    pools = "Default,Other,Fallback"
    a, b = "a:1:1:0:Default,Other:1", "b:1:1:0:Fallback:1"
    command("APPLY", 1, pools, a, b)
    command("HEALTH", now - 10)
    first = submit("user-a", "first", "Default")
    blocked()
    command("HEALTH", now + 100)
    expect(f"START%first%{first}%a:1")
    second = submit("user-b", "second", "Other")
    blocked()
    third = submit("user-c", "third", "Other/Fallback")
    expect(f"START%third%{third}%b:1")
    command("APPLY", 2, pools, f"a:1:1:{now-1}:Default,Other:2", b)
    command("COMPLETE", "first", first, 0)
    expect(f"FINISH%first%{first}%0")
    blocked()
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
