"""Run unmodified Java dTM classes and the Python worker on two simulated hosts.

Run inside the local Perl-free dTM provider image with the checkout mounted
read-only and networking disabled. Only the in-container loopback socket is used.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
UNITS = {"alpha": "SuccessExec", "beta": "DiffPgmOut"}

# No shell, remote daemon, or command string parsing. Only the staged worker
# is executable through this transport, with the original UnitTask arguments.
TRANSPORT = '''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

host, worker, task, work = sys.argv[1:]
assert host in ("worker-a", "worker-b")
assert Path(worker) == Path(__file__).parent / "dtm/bin/dtm_runUTM.py"
os.environ["SIMULATED_HOST"] = host
os.execv(worker, [worker, task, work])
'''

DRIVER = '''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

flag, unit = sys.argv[1:]
assert flag == "-unit"
env = os.environ
work = Path(env["TEST_WORK_DIR"])
task = env["DTM_TASK_ID"]
source = Path(env["CTI_GROUPS"]) / unit / "Src" / "case.txt"
result = Path(env["CTI_MSGS_FILE"])
assert result == work / "TMmsgs" / ("result." + task)
assert source.parent == Path(env["UNITSRCPATH"])
actual = work / unit / "case.out"
actual.write_text(source.read_text().upper())
verdict = "SuccessExec" if actual.read_bytes() == source.with_suffix(".master").read_bytes() else "DiffPgmOut"
result.write_text(unit + "/case.txt " + verdict + "\\n")
print(env["DTM_GROUP_ID"], task, env["SIMULATED_HOST"], unit, env["FIXTURE_MESSAGE"])
'''


def executable(path, content):
    path.write_text(content)
    path.chmod(0o755)


def stage(home):
    for name in ("dtm/lib/dtm_classic.py", "dtm/bin/dtm_runUTM.py", "Scripts/drivers/meta-driver.py"):
        target = home / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    executable(home / "local-transport", TRANSPORT)
    executable(home / "Scripts/drivers/fixture.py", DRIVER)
    work = home / "work"
    (work / "TMmsgs").mkdir(parents=True)
    for name in UNITS:
        src = home / "groups/Regression" / name / "Src"
        src.mkdir(parents=True)
        (src / "case.txt").write_text(name + "\n")
        (src / "case.master").write_text("ALPHA\n" if name == "alpha" else "DELIBERATE MISMATCH\n")
    (work / "TMEnv").write_text(
        f'export CTI_HOME="{home}"\nexport CTI_GROUPS="$CTI_HOME/groups"\n'
        f'export TEST_WORK_DIR="{work}"\nexport DTM_USE_REAL_WORKDIR="true"\n'
        'export DTM_WORKER_DRIVER="python"\nexport UNIT_DRIVER="fixture.py"\nexport FIXTURE_MESSAGE="saved value"\n')
    # Use the production DTD and isolate both machines in a private Default pool.
    header = (ROOT / "dtm/conf/dTM_conf.xml").read_text().split("\n<dTM>", 1)[0]
    config = home / "dtm.xml"
    path = escape(str(home))
    config.write_text(header + f"""
<dTM>
  <server>
    <dtmhome>{path}/dtm</dtmhome><host>127.0.0.1</host>
    <port>6969</port><auxport>6970</auxport><rsh>{path}/local-transport</rsh>
    <loadmonitor>unused</loadmonitor><loadmonport>6971</loadmonport><loadmontimeout>1</loadmontimeout>
    <sysinfo>unused</sysinfo><admin>fixture</admin><webaccount>fixture</webaccount>
    <defworkdir>{path}/work</defworkdir><defservice>native</defservice>
    <log>server.log</log><errorlog>error.log</errorlog><launchgroupwait>250</launchgroupwait>
  </server>
  <machine><host>worker-a</host><os>Linux</os><arch>aarch64</arch><cpus>1</cpus></machine>
  <machine><host>worker-b</host><os>Linux</os><arch>aarch64</arch><cpus>1</cpus></machine>
  <pool><name>Default</name><host>worker-a</host><host>worker-b</host></pool>
  <user><name>fixture</name><mpool>Default</mpool><priority>2</priority></user>
</dTM>
""")
    return config, work


def check(home):
    assert not shutil.which("perl"), "Use the Perl-free provider image"
    config, work = stage(home)
    classes = home / "classes"
    classes.mkdir()
    subprocess.run(["javac", "-d", classes, *sorted((ROOT / "dtm/src").glob("*.java")),
                    Path(__file__).with_name("WorkerDispatch.java").resolve()], cwd=home, check=True, timeout=60)
    job = subprocess.run(["java", "-cp", classes, "WorkerDispatch", config, work],
                         cwd=home, text=True, capture_output=True, timeout=35)
    logs = {path.name: path.read_text() for path in work.glob("runUTM.out.*")}
    assert job.returncode == 0, (job.stdout, job.stderr, logs)
    replies = [line[6:] for line in job.stdout.splitlines() if line.startswith("REPLY ")]
    accepted = [line.split("%", 1)[1] for line in replies if line.startswith("ACCEPT%")]
    assert len(accepted) == 2 and "GRPOPEN" in replies, replies
    assert sorted(line[7:] for line in replies if line.startswith("FINISH%")) == sorted(accepted), replies
    assert len(re.findall(r"Task Completed\(0, 0, [1-9]\d*,", job.stdout)) == 2, job.stdout
    assert "Process error" not in job.stdout, job.stdout
    group = accepted[0].split(":")[0]
    for task, (name, verdict) in enumerate(UNITS.items(), 1):
        unit = "Regression/" + name
        host = "worker-" + name[0]
        identity = f"{group}:{task}:{unit}"
        assert accepted[task - 1] == identity
        assert f"MSG%Launching {identity} on {host}" in replies
        command = (work / f"TMmsgs/dTMcmdline.{task}").read_text().split()
        assert command == [str(home / "local-transport"), host, str(home / "dtm/bin/dtm_runUTM.py"),
                           "-id=" + identity, "-w=" + str(work)], command
        assert f"{group} {task} {host} {unit} saved value" in logs[f"runUTM.out.{task}"], logs
        assert (work / unit / "case.out").read_text() == name.upper() + "\n"
        assert (work / f"TMmsgs/result.{task}").read_text() == f"{unit}/case.txt {verdict}\n"
    return {"scheduler": "Classic Java TaskScheduler", "transport": "local simulated hosts",
            "worker": "dtm_runUTM.py", "pool": "Default", "hosts": ["worker-a", "worker-b"],
            "accepted": 2, "finished": 2, "dispatch_retries": 0, "case_results": UNITS,
            "worker_pid_and_return_markers": True, "saved_environment": True,
            "group_and_slots_released": True, "perl_on_path": False}


if __name__ == "__main__":
    with TemporaryDirectory(prefix="java-worker-") as directory:
        print(json.dumps(check(Path(directory).resolve()), indent=2))
