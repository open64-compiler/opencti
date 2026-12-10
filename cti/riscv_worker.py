"""SSH gateway for a site-owned RISC-V compiler environment.

Job requests select captured case data only. Executables, environment and output
root come from the worker's private configuration, never browser commands.
Each job has a persistent directory; repeat submission cannot execute it twice.
"""
import argparse
import base64
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import traceback

from cti.adoption import private_json
from cti.api import unique_keys
from cti.records import canonical
from cti.riscv_import import profile_fields, relative
from cti.riscv_recipes import load_recipes, resolve_recipe, validate_selection
from cti.store import sha256
from cti.worker_checks import check

LIMIT=64*1024*1024


def publish(path,data):
    temporary=path.with_suffix('.tmp')
    with temporary.open('wb') as stream:
        stream.write(canonical(data));stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)


def configuration(path):
    config=private_json(path,65536)
    required = {'schema', 'runner', 'spool', 'environment'}
    if not required <= config.keys() <= required | {'recipes'} or config['schema'] != 'opencti.riscv-worker/v1':
        raise ValueError('Invalid worker configuration')
    paths = {'runner', 'spool'} | ({'recipes'} & config.keys())
    if any(not isinstance(config[key], str) or not Path(config[key]).is_absolute() for key in paths):
        raise ValueError('Worker runner, spool and recipe registry paths must be absolute.')
    env=config['environment']
    if not isinstance(env,dict) or any(not isinstance(k,str) or not (k.startswith('OPEN64_') or k in ('CTI_HOME','PATH','LD_LIBRARY_PATH')) or not isinstance(v,str) or '\0' in v for k,v in env.items()):
        raise ValueError('Invalid explicit toolchain environment')
    os.environ.update(env)
    return config


def runner_for(config):
    spec=importlib.util.spec_from_file_location('opencti_site_riscv_runner',config['runner'])
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def profile_tools(config, runner, profile):
    coverage, march, abi, optimization = profile
    scalar_extensions = getattr(runner, "ZIHINTNTL_ARCHES", {"rv64gc_zihintntl", "rv64gc_zihintntl1p0"})
    compile_arches = getattr(runner, "PROJECTED_ARCHES", {"rv64gc", "rv64gcv"})
    arches = compile_arches | scalar_extensions if coverage == "frontend-whirl" else compile_arches
    if (coverage not in {"frontend-whirl", "compile"} or march not in arches
            or abi not in {"lp64", "lp64d"} or (march == "rv64gcv" and abi != "lp64d")
            or optimization not in {"-O0", "-O1", "-O2", "-O3"}):
        raise ValueError("The requested coverage, ISA, ABI or optimization is outside this worker's regression profiles.")

    env = os.environ
    commands = {"frontend": env.get("OPEN64_RV64_CLANG_FRONTEND", ""),
                "ir_b2a": Path(env.get("OPEN64_RV64_IR_TOOLS", "")) / "ir_b2a"}
    paths = {"sysroot": Path(env.get("OPEN64_RV64_SYSROOT", "")),
             "Clang resource headers": Path(env.get("OPEN64_CLANG_RESOURCE_DIR", "")) / "include"}
    if coverage == "compile":
        commands.update(driver=env.get("OPEN64_RV64_DRIVER", ""),
                        assembler=env.get("OPEN64_RV64_LLVM_CLANG", ""))
        paths["compiler phases"] = Path(env.get("OPEN64_RV64_PHASE_DIR", ""))
    for name, path in commands.items():
        if not Path(path).is_absolute() or not Path(path).is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Required worker executable unavailable: {name}.")
    for name, path in paths.items():
        if not path.is_absolute() or not path.is_dir():
            raise ValueError(f"Required worker directory unavailable: {name}.")
    if not any((paths["sysroot"] / include).is_dir() for include in ("usr/include", "usr/riscv64-linux-gnu/include")):
        raise ValueError("RISC-V sysroot headers unavailable.")
    return {"runner_sha256": sha256(Path(config["runner"]).read_bytes()),
            "profile": profile,
            "tools": {key: sha256(Path(path).read_bytes()) for key, path in commands.items()},
            "scope": "Path and executable identity checks. Compiler behavior and runtime are unverified."}


def matches_submission(pinned, observed):
    if pinned == observed:
        return True
    # A pre-upgrade ticket pinned three executable hashes under environment keys.
    legacy_scope = "Recorded tool hashes; not a complete runtime/library replay closure"
    if not isinstance(pinned, dict) or pinned.get("scope") != legacy_scope:
        return False
    keys = ("OPEN64_RV64_CLANG_FRONTEND", "OPEN64_RV64_DRIVER", "OPEN64_RV64_LLVM_CLANG")
    legacy = {"runner_sha256": observed["runner_sha256"], "scope": legacy_scope,
              "tools": {key: sha256(Path(os.environ[key]).read_bytes()) for key in keys}}
    return legacy == pinned


def case_source(suite, item):
    case = item["case"]
    path = suite.joinpath(*relative(case["source"]).parts)
    if path.resolve() != suite.resolve() / relative(case["source"]) or path.is_symlink():
        return check("blocked", "source_link", "Source path contains a symbolic link."), path
    if not path.is_file():
        return check("blocked", "source_missing", "Source is missing from the worker's suite."), path
    if path.stat().st_size > 8 * 1024 * 1024 or sha256(path.read_bytes()) != item["source_sha256"]:
        return check("blocked", "source_mismatch", "Worker source differs from the retained snapshot."), path
    if path.suffix in {".C", ".cc", ".cpp", ".cxx"}:
        libcxx = Path(os.environ.get("OPEN64_RV64_LIBCXX_INCLUDE_DIR", ""))
        if not libcxx.is_absolute() or not libcxx.is_dir():
            return check("blocked", "libcxx_missing", "Required libc++ headers are unavailable."), path
    return check("eligible", "source_match", "Worker source matches the retained snapshot."), path


def probe(config, request):
    connected = check("connected", "gateway_replied", "SSH gateway connected.")
    if set(request) == {"action"}:
        return {"connection": connected}
    if set(request) != {"action", "profile", "cases"}:
        raise ValueError("Unexpected probe fields.")
    profile = request["profile"]
    if not isinstance(profile, list) or len(profile) != 4 or not all(isinstance(part, str) for part in profile):
        raise ValueError("Expected a coverage, ISA, ABI and optimization profile.")
    items = request["cases"]
    if not isinstance(items, list) or not 1 <= len(items) <= 128:
        raise ValueError("Probe requires 1–128 retained cases.")
    selections = [validate_selection(item) for item in items]
    if len({item["test"] for item in selections}) != len(selections):
        raise ValueError("Duplicate test identity in probe.")
    try:
        registry = load_recipes(config)
        runner = runner_for(config)
        provenance = profile_tools(config, runner, profile)
        if not runner.TESTSUITE.is_dir():
            raise ValueError("The worker's imported GCC suite is unavailable.")
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        return {"connection": connected, "profile": check("blocked", "profile_prerequisite", str(exc))}
    cases = {}
    for item in selections:
        try:
            approved = resolve_recipe(registry, item)
            if profile_fields(approved["case"]) != profile:
                raise ValueError("Recipe does not match the requested profile.")
            cases[item["test"]], _ = case_source(runner.TESTSUITE, approved)
        except (OSError, ValueError) as exc:
            cases[item["test"]] = check("blocked", "recipe_unavailable", str(exc))
    return {"connection": connected, "profile": check("checked", "declared_prerequisites",
            "Declared tool and header prerequisites checked. Compiler behavior remains unverified."),
            "provenance": provenance, "cases": cases}


def execute(config, directory):
    job=json.loads((directory/'request.json').read_bytes())
    result={'state':'completed','id':job['id'],'request_sha256':sha256(canonical(job)), 'cases':[]}
    started = False
    try:
        registry = load_recipes(config)
        approved = [resolve_recipe(registry, item) for item in job["cases"]]
        runner = runner_for(config)
        fields = profile_fields(approved[0]["case"])
        if any(profile_fields(item["case"]) != fields for item in approved):
            raise ValueError("Job contains different execution profiles.")
        provenance = profile_tools(config, runner, fields)
        result["provenance"] = provenance
        pinned = job.get("worker_provenance")
        if not matches_submission(pinned, provenance):
            raise ValueError("Worker tools changed after submission preflight. Check the profile again.")
        result["provenance"] = pinned
        # Compile from a private suite snapshot, never the mutable installed inputs.
        suite = directory / 'suite-snapshot'
        suite.mkdir()
        suite_inventory = {}
        size = 0
        for original in sorted(runner.TESTSUITE.rglob('*')):
            if original.is_symlink(): raise ValueError('Suite symlinks require explicit dependency capture')
            if not original.is_file(): continue
            name = original.relative_to(runner.TESTSUITE)
            before = original.stat()
            data = original.read_bytes()
            after = original.stat()
            size += len(data)
            if size > 256*1024*1024: raise ValueError('Suite snapshot exceeds worker limit')
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                raise ValueError('Suite changed during snapshot')
            target = suite / name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
            target.chmod(0o444)
            suite_inventory[name.as_posix()] = sha256(data)
        runner.TESTSUITE = suite
        result['suite_sha256'] = sha256(canonical(suite_inventory))
        publish(directory/'suite-manifest.json',suite_inventory)
        sources = []
        for item in approved:
            status, source = case_source(suite, item)
            if status["state"] != "eligible":
                raise ValueError(f'{item["case"]["source"]}: {status["message"]}')
            sources.append(source)
        publish(directory / "execution.json", {"state": "running"})
        started = True
        for index, (item, source) in enumerate(zip(approved, sources)):
            work=directory/('case-'+str(index));work.mkdir()
            case=dict(item['case'])
            try:
                outcome,native=runner.compile_source(case,work)
            except Exception:
                (work/'worker-error.log').write_text(traceback.format_exc())
                outcome,native='worker-error','unknown'
            case.update(outcome=outcome,native_object=native)
            (work/'result.json').write_bytes(canonical(case))
            files=[]
            for path in sorted(work.rglob('*')):
                if path.is_symlink(): raise ValueError('Worker output symlink requires separate preservation qualification')
                if not path.is_file():continue
                data=path.read_bytes()
                if len(data)>8*1024*1024: raise ValueError('Worker artifact exceeds collection limit; retained remotely')
                files.append({'path':path.relative_to(work).as_posix(),'sha256':sha256(data),'data':base64.b64encode(data).decode()})
            source_data=source.read_bytes()
            if sha256(source_data)!=item['source_sha256']: raise ValueError('Source changed during execution')
            files.append({'path':'source/'+case['source'],'sha256':sha256(source_data),'data':base64.b64encode(source_data).decode()})
            result['cases'].append({'test':item['test'],'original_attempt':item['original_attempt'],'result':case,'files':files})
            if len(canonical(result))>LIMIT: raise ValueError('Result exceeds collection limit; all artifacts remain in remote job directory')
    except Exception as exc:
        (directory/'worker-error.log').write_text(traceback.format_exc())
        result = {"state": "error" if started else "preflight_failed", "id": job["id"],
                  "request_sha256": sha256(canonical(job)), "message": str(exc)[:2048],
                  "observed_provenance": result.get("provenance")}
    publish(directory/'response.json',result)


def gateway(config_path,config,request):
    if request.get("action") == "probe":
        return probe(config, request)
    if request.get('action')!='submit':raise ValueError('Unknown gateway operation')
    if set(request) != {"action", "job"}:
        raise ValueError("Unexpected gateway request fields.")
    job = request["job"]
    if not isinstance(job, dict) or set(job) != {"id", "worker_provenance", "cases"}:
        raise ValueError("Unexpected job fields.")
    ticket = job["id"]
    if not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket):raise ValueError('Invalid job identity')
    if not isinstance(job.get('cases'),list) or not 1<=len(job['cases'])<=40:raise ValueError('Invalid selected case set')
    selections = [validate_selection(item) for item in job['cases']]
    if len({item['test'] for item in selections}) != len(selections):
        raise ValueError('Duplicate test identity in submission.')
    spool=Path(config['spool']);spool.mkdir(parents=True,exist_ok=True,mode=0o700)
    if spool.is_symlink():raise ValueError('Worker spool must not be a symlink')
    directory=spool/ticket;directory.mkdir(exist_ok=True,mode=0o700)
    if directory.is_symlink():raise ValueError('Worker job directory must not be a symlink')
    with (directory/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        original=directory/'request.json'
        if original.exists():
            if original.read_bytes()!=canonical(job):raise ValueError('Job identity already bound to another request')
        else:
            publish(original,job)
            # Publish launch intent before spawning. A crash here stays unknown;
            # retry must never turn uncertain intent into duplicate execution.
            publish(directory/'launch.json',{'state':'launch_intent'})
            with (directory/'launcher.log').open('ab') as log:
                child=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'--config',str(config_path),'--execute',ticket],
                    stdout=log,stderr=log,start_new_session=True,env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1])})
            publish(directory/'launch.json',{'state':'running','pid':child.pid})
        response=directory/'response.json'
        if response.exists():
            if response.stat().st_size>LIMIT:raise ValueError('Response exceeds collection limit')
            return json.loads(response.read_bytes())
        launch=json.loads((directory/'launch.json').read_bytes())
        pid=launch.get('pid')
        if pid:
            try:os.kill(pid,0)
            except ProcessLookupError:return {'state':'unknown','message':'Worker exited before completion; evidence retained remotely'}
        if not pid:
            return {"state": "unknown"}
        return {"state": "running" if (directory / "execution.json").exists() else "preflighting"}


def main():
    sys.dont_write_bytecode=True
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--execute')
    args=parser.parse_args()
    try:
        config=configuration(args.config)
        if args.execute:
            if not re.fullmatch('[0-9a-f]{32}',args.execute):raise ValueError('Invalid job identity')
            execute(config,Path(config['spool'])/args.execute)
            return
        raw=sys.stdin.buffer.read(1024*1024+1)
        if len(raw)>1024*1024:raise ValueError('Request too large')
        response=gateway(args.config.resolve(),config,json.loads(raw, object_pairs_hook=unique_keys))
    except Exception as exc:response={'error':str(exc)}
    sys.stdout.buffer.write(canonical(response)+b'\n')


if __name__=='__main__':main()
