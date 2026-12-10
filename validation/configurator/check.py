"""Compare the Python configurator with the original Perl deployment command."""

import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASE = "13a7f0b47134c653ef20ffbaf5036312a05fe670"
sys.path.insert(0, str(ROOT))
CONFIG = runpy.run_path(str(ROOT / "configure.py"))
TEMPLATES = CONFIG["TEMPLATES"]
RUNTIME = subprocess.check_output(["git", "grep", "-l", "-F", CONFIG["DEFAULT_PERL"], "HEAD", "--",
                                  *CONFIG["RUNTIME_DIRS"]], cwd=ROOT, text=True).splitlines()
RUNTIME = tuple(line.removeprefix("HEAD:") for line in RUNTIME)


def run(command, directory, env, inputs="", code=0):
    result = subprocess.run(command, cwd=directory, env=env, input=inputs, text=True,
                            capture_output=True, timeout=60)
    assert result.returncode == code, (command, result.returncode, result.stdout, result.stderr)
    return result


def responses(root, perl, java, *, webroot=""):
    return "\n".join((str(root), "ctiadmin", "dtm.example.test", "7123", "7124", perl, str(java), "-Xmx768m",
                      "5123", "/usr/bin/ssh", "cti.example.test", "www-test", webroot, ""))


def sample(root):
    root.mkdir()
    shutil.copytree(ROOT / "cti", root / "cti", ignore=shutil.ignore_patterns("__pycache__"))
    files = dict.fromkeys((*TEMPLATES, *RUNTIME, "configure.py", "configure.pl",
                          "lib/CTI_lib.pm", "lib/TestInfo.pm", "dtm/lib/DTM_lib.pm", "bin/TM.pl"))
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    target = root / "Scripts/example"
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(b"#!/usr/local/bin/perl -w\n# /usr/local/bin/perl on legacy hosts\n")
    target.chmod(0o755)
    (root / "Scripts/example-link").symlink_to("example")
    return (*RUNTIME, "Scripts/example")


def compare(root, perl):
    root.mkdir()
    deployment = root / "deployment"
    home = root / "home"
    home.mkdir()
    java = root / "jdk"
    (java / "bin").mkdir(parents=True)
    probe = java / "bin/java"
    probe.write_text('#!/bin/sh\nprintf \'java version "1.8.0_392"\\n\' >&2\n')
    probe.chmod(0o755)
    env = {**os.environ, "HOME": str(home), "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}
    env["LOGNAME"] = subprocess.check_output(["id", "-un"], text=True).strip()
    env.pop("USER", None)
    prompts = responses(deployment, perl, java)
    runtime = sample(deployment)
    old = subprocess.check_output(["git", "show", f"{BASE}:configure.pl"], cwd=ROOT)
    oracle = deployment / "configure.pl"
    oracle.write_bytes(old)
    run([perl, oracle], deployment, env, prompts)
    paths = tuple(dict.fromkeys((*TEMPLATES, *runtime)))
    captured = {name: (deployment / name).read_bytes() for name in paths}
    modes = {name: stat.S_IMODE((deployment / name).stat().st_mode) for name in paths}
    link = home / "public_html/CTI"
    assert link.readlink() == deployment
    link.unlink()
    deployment.rename(root / "old")

    entries = [[sys.executable, "./configure.py"], ["./configure.py"], [perl, "./configure.pl"], ["./configure.pl"]]
    for number, command in enumerate(entries):
        sample(deployment)
        archive = deployment / "validation/evidence"
        archive.parent.mkdir()
        evidence = b"retained /usr/local/bin/perl and {CONFIGURE_ctihome}\n"
        archive.write_bytes(evidence)
        assert "Required Java '1.8.0'" in run(command, deployment, env, prompts).stdout
        for name in paths:
            assert (deployment / name).read_bytes() == captured[name], name
            assert stat.S_IMODE((deployment / name).stat().st_mode) == modes[name], name
        assert (deployment / "Scripts/example-link").readlink() == Path("example")
        assert archive.read_bytes() == evidence
        assert link.readlink() == deployment
        assert "Updated" not in run(command, deployment, env, prompts).stdout
        link.unlink()
        deployment.rename(root / f"python-{number}")

    sample(deployment)
    snapshots = {name: (deployment / name).read_bytes() for name in paths}
    probe.write_text('#!/bin/sh\nprintf \'java version "1.4.2"\\n\' >&2\n')
    rejected = run(entries[0], deployment, env, prompts, code=1)
    assert "Java 1.5 or greater" in rejected.stderr
    missing_tool = run(entries[0], deployment, env, responses(deployment, "/missing/cti/perl", java), code=1)
    assert "/missing/cti/perl" in missing_tool.stderr
    incomplete = run(entries[0], deployment, env, "", code=1)
    assert incomplete.stderr.startswith("ERROR:")
    assert all((deployment / name).read_bytes() == before for name, before in snapshots.items())
    assert not link.exists()
    return {"matched_template_count": len(TEMPLATES), "matched_perl_runtime_files": len(runtime),
            "invocation_forms": ["python3 configure.py", "./configure.py", "perl configure.pl", "./configure.pl"],
            "executable_mode_and_symlink_preserved": True, "default_web_link_and_repeat_run": True,
            "dependency_and_eof_failures_leave_deployment_unchanged": True, "original_evidence_preserved": True}


def docker_check(image, folder):
    folder.mkdir()
    sample(folder / "deployment")
    identity = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True).strip()
    script = """
        cd /fixture/deployment
        unset CTI_HOME DTM_HOME DTM_CONF DTM_JAVA_HOME
        ./configure.py
        grep -Fx CTI_HOME=/fixture/deployment lib/CTI_global.env
        perl -Ilib -MCTI_lib -MTestInfo -e '
            die unless $CTI_lib::CTI_HOME eq "/fixture/deployment";
            die unless DTM_lib::get_dtm_java_home() eq "/usr";
            do "./cti_regression/cti_regression.sched" or die $@ || $!;
            do "./cti_perf/perf.sched" or die $@ || $!;
            die unless @Test_Schedule == 3;
            die if grep { ! -f $_->{OPTIONS} } @Test_Schedule;
        '
        /bin/sh -ec '. cti_regression/cti_regression.opt; test "$CTI_GROUPS" = /fixture/deployment/cti_groups'
        /bin/sh -ec '. lib/CTI_global.env; test "$CTI_HOME" = /fixture/deployment'
        python3 -c 'import xml.etree.ElementTree as ET; root = ET.parse("dtm/conf/dTM_conf.xml"); assert root.find(".//host").text == "dtm.example.test"'
    """
    result = run(["docker", "run", "--rm", "-i", "--pull=never", "--network", "none", "--read-only",
                  "--mount", f"type=bind,source={folder},target=/fixture", "--entrypoint", "/bin/sh", identity, "-ec", script],
                 ROOT, os.environ, responses(Path("/fixture/deployment"), "/usr/local/bin/perl", "/usr", webroot="cti"))
    assert "Required Java '17." in result.stdout
    return {"image": identity, "java": result.stdout.split("Required Java '", 1)[1].split("'", 1)[0],
            "legacy_environment_dtm_xml_and_perl_schedule_consumers": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker-image", help="Use an existing Linux image to check real Java and Perl consumers")
    args = parser.parse_args()
    perl = shutil.which("perl")
    assert perl, "Perl is needed for the legacy oracle"
    temp_root = "/private/tmp" if Path("/private/tmp").is_dir() else None
    with TemporaryDirectory(prefix="cti-configurator-", dir=temp_root) as directory:
        root = Path(directory).resolve()
        report = {"perl_baseline": BASE, **compare(root / "parity", perl)}
        if args.docker_image:
            report["docker"] = docker_check(args.docker_image, root / "docker")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
