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
from cti.records import canonical
from cti.riscv_import import relative
from cti.store import sha256

LIMIT=64*1024*1024


def publish(path,data):
    temporary=path.with_suffix('.tmp')
    with temporary.open('wb') as stream:
        stream.write(canonical(data));stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)


def configuration(path):
    config=private_json(path,65536)
    if set(config)!={'schema','runner','spool','environment'} or config['schema']!='opencti.riscv-worker/v1':
        raise ValueError('Invalid worker configuration')
    if not all(isinstance(config[k],str) and Path(config[k]).is_absolute() for k in ('runner','spool')):
        raise ValueError('Worker runner and spool must be absolute')
    env=config['environment']
    if not isinstance(env,dict) or any(not isinstance(k,str) or not (k.startswith('OPEN64_') or k in ('CTI_HOME','PATH','LD_LIBRARY_PATH')) or not isinstance(v,str) or '\0' in v for k,v in env.items()):
        raise ValueError('Invalid explicit toolchain environment')
    os.environ.update(env)
    return config


def runner_for(config):
    spec=importlib.util.spec_from_file_location('opencti_site_riscv_runner',config['runner'])
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    required=('OPEN64_RV64_CLANG_FRONTEND','OPEN64_RV64_DRIVER','OPEN64_RV64_LLVM_CLANG')
    for key in required:
        path=os.environ.get(key,'')
        if not Path(path).is_file() or not os.access(path,os.X_OK): raise ValueError('Required worker executable unavailable: '+key)
    inspector=Path(os.environ.get('OPEN64_RV64_IR_TOOLS',''))/'ir_b2a'
    if not inspector.is_file() or not os.access(inspector,os.X_OK): raise ValueError('Required ir_b2a unavailable')
    for key in ('OPEN64_RV64_PHASE_DIR','OPEN64_RV64_SYSROOT','OPEN64_CLANG_RESOURCE_DIR'):
        if not os.environ.get(key) or not Path(os.environ[key]).is_dir(): raise ValueError('Required worker directory unavailable: '+key)
    provenance={'runner_sha256':sha256(Path(config['runner']).read_bytes()),
                'tools':{key:sha256(Path(os.environ[key]).read_bytes()) for key in required},
                'scope':'Recorded tool hashes; not a complete runtime/library replay closure'}
    return module,provenance


def execute(config, directory):
    job=json.loads((directory/'request.json').read_bytes())
    result={'state':'completed','id':job['id'],'request_sha256':sha256(canonical(job)), 'cases':[]}
    try:
        runner,provenance=runner_for(config)
        if job.get('worker_provenance') is not None and job['worker_provenance'] != provenance:
            raise ValueError('Worker tools changed after submission preflight')
        result['provenance']=provenance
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
        for index, item in enumerate(job['cases']):
            work=directory/('case-'+str(index));work.mkdir()
            case=dict(item['case'])
            source=runner.TESTSUITE.joinpath(*relative(case['source']).parts)
            if runner.TESTSUITE.resolve() not in source.resolve().parents or source.is_symlink() or sha256(source.read_bytes())!=item['source_sha256']:
                raise ValueError('Worker test source differs from submitted snapshot: '+case['source'])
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
        result={'state':'error','id':job['id'],'message':str(exc)+'; available evidence retained in the remote job spool'}
    publish(directory/'response.json',result)


def gateway(config_path,config,request):
    if request.get('action')=='probe':
        try:
            _,provenance=runner_for(config)
            return {'state':'ready','provenance':provenance}
        except Exception as exc:return {'state':'unavailable','message':str(exc)}
    if request.get('action')!='submit':raise ValueError('Unknown gateway operation')
    job=request['job'];ticket=job['id']
    if not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket):raise ValueError('Invalid job identity')
    if not isinstance(job.get('cases'),list) or not 1<=len(job['cases'])<=40:raise ValueError('Invalid selected case set')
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
        return {'state':'running' if pid else 'unknown'}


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
        response=gateway(args.config.resolve(),config,json.loads(raw))
    except Exception as exc:response={'error':str(exc)}
    sys.stdout.buffer.write(canonical(response)+b'\n')


if __name__=='__main__':main()
