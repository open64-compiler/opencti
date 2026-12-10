"""Durable SSH-only RISC-V submissions; original imported records are read-only."""
import base64
import json
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryFile
from threading import Event, Thread, Lock
import time

from .adoption import private_json
from .api import APIError, Route
from .catalog import Catalog
from .ingest import Batch, row, BINARY_LIMIT
from .launch_options import DEFAULT_PRESET
from .ssh_hosts import valid_host
from .records import canonical, identity
from .riscv_import import relative
from .store import sha256

PREFIX = 'riscv-ssh-job:'
CAMPAIGN = 'riscv-ssh-submissions'
LIMIT = 64 * 1024 * 1024


class RiscvJobs:
    machine_id = "riscv-ssh"

    def __init__(self, store, sources, config=None):
        self.store, self.sources = store, sources
        self.config = private_json(Path(config), 16384) if config else None
        if self.config:
            if set(self.config) != {'schema', 'host', 'worker', 'worker_config', 'label'} or self.config['schema'] != 'opencti.riscv-ssh/v1':
                raise ValueError('Invalid RISC-V SSH configuration')
            if not valid_host(self.config['host']): raise ValueError('Invalid authorized SSH alias')
            label = self.config["label"]
            if not isinstance(label, str) or not label.strip() or len(label) > 100:
                raise ValueError("Configure a RISC-V worker display label of 1–100 characters")
            for key in ('worker', 'worker_config'):
                if not isinstance(self.config[key], str) or not self.config[key].startswith('/') or any(c in self.config[key] for c in '\n\r\0'):
                    raise ValueError('Worker and configuration paths must be absolute')
        self.worker = {'state': 'not_configured', 'message': 'SSH worker not configured. Set up the verification computer connection; execution on this MacBook is disabled.'}
        self.verified = 0
        self.stop = Event()
        self.lock = Lock()
        if self.config:
            self.worker = {'state': 'unchecked', 'message': 'Verification computer configured; check SSH and prerequisites before submitting.'}
            self.thread = Thread(target=self.poll, daemon=True)
            self.thread.start()

    def close(self):
        self.stop.set()

    def rpc(self, request):
        if not self.config: raise ValueError('Verification computer is not configured')
        command = shlex.join(['python3', '-B', self.config['worker'], '--config', self.config['worker_config']])
        with TemporaryFile() as output:
            result = subprocess.run(['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=5',
                                     '--', self.config['host'], command], input=canonical(request), stdout=output,
                                    stderr=subprocess.DEVNULL, timeout=35)
            if result.returncode or output.tell() > LIMIT: raise ValueError('SSH worker unavailable or response exceeded limit; check host key, authentication and configuration')
            output.seek(0)
            response = json.load(output)
        if response.get('error'): raise ValueError(response['error'])
        return response

    def probe(self):
        if not self.config: return self.worker
        try:
            response = self.rpc({'action': 'probe'})
            if response.get('state') != 'ready': raise ValueError(response.get('message', 'Worker prerequisites unavailable'))
            self.worker = {'state': 'ready', 'message': 'SSH connected; required worker paths available. Execution is on the verification computer.', 'provenance': response.get('provenance', {})}
            self.verified = time.monotonic()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            self.worker = {'state': 'unavailable', 'message': str(exc)}
            self.verified = 0
        return self.worker

    def descriptors(self):
        cases = {}
        for source in self.sources:
            try:
                catalog = Catalog(source)
                records = source.records()
            except (OSError, ValueError): continue
            campaigns = {r['key'][0] for r in records if r['kind']=='campaign' and r['data'].get('group')=='riscv-gcc'}
            for record in records:
                if record['kind'] != 'attempt' or record['key'][0] not in campaigns: continue
                key = record['key']; aid = identity('attempt', key)
                entries = {e['path']: e['sha256'] for e in catalog.manifests.get(aid, {}).get('entries', [])}
                if not entries.get('case/result.json'): continue
                case = json.loads(source.read_object(entries['case/result.json'], BINARY_LIMIT))
                source_digest = entries.get('source/' + case['source'])
                profile = 'riscv-' + sha256(canonical([case.get(k) for k in ('coverage','march','abi','optimization')]))[:20]
                cases[key[2], profile] = {'case': case, 'source_sha256': source_digest, 'original_attempt': aid,
                                         'profile': profile, 'test': key[2]}
        return cases

    def catalog(self):
        descriptors = self.descriptors()
        fresh = self.worker['state']=='ready' and time.monotonic()-self.verified < 300
        choices, compilers = {}, {}
        for (test, profile), spec in descriptors.items():
            if not spec['source_sha256']: continue
            compilers[profile] = 'Verification candidate · ' + ' / '.join(str(spec['case'].get(k,'')) for k in ('coverage','march','abi','optimization'))
            if fresh: choices.setdefault(test, []).append({'machine':self.machine_id,'compiler':profile,'preset':DEFAULT_PRESET,'editable':False})
        worker = self.worker if fresh or self.worker['state']!='ready' else {'state':'stale','message':'Worker prerequisite check expired; check again before submitting.'}
        availability = {}
        for (test, _), spec in descriptors.items():
            if spec["source_sha256"]:
                availability[test] = worker["message"]
            else:
                availability.setdefault(test, "The retained case has no source snapshot. Reimport it with the matching suite.")
        return {
            "machines": [{"id": self.machine_id,
                          "label": (self.config or {}).get("label", "RISC-V verification computer"),
                          "platform": "RISC-V GCC verification", "status": worker,
                          "probe_url": "/v1/riscv/probe", "submission_url": "/v1/riscv/submissions"}],
            "choices": choices,
            "compilers": [{"machine": self.machine_id, "id": key, "label": label}
                          for key, label in compilers.items()],
            "availability": availability,
            "worker": worker,
        }

    def submit(self, body):
        if set(body)-{'request_id','machine','compiler','tests','preset','optimization','flags'}: raise APIError(400,'invalid_job','Unexpected job fields')
        ticket, tests, profile = body.get('request_id'), body.get('tests'), body.get('compiler')
        if (not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket) or not isinstance(tests,list)
                or not 1<=len(tests)<=40 or any(not isinstance(t,str) for t in tests) or len(set(tests))!=len(tests)
                or not isinstance(profile,str) or body.get('machine')!=self.machine_id or body.get('optimization') or body.get('flags')
                or body.get('preset',DEFAULT_PRESET)!=DEFAULT_PRESET): raise APIError(400,'invalid_job','Choose 1–40 RISC-V cases with their fixed profile')
        with self.lock:
            previous = self.job(ticket)
            selection = {'tests':sorted(tests),'profile':profile}
            if previous:
                if previous['selection'] != selection: raise APIError(409,'request_changed','Submission identity already has different tests')
                return {'id':ticket,'state':previous['state']}
            available = self.catalog()
            if any(not any(c['compiler']==profile for c in available['choices'].get(test,[])) for test in tests):
                raise APIError(409,'worker_unavailable',available['worker']['message'])
            descriptors = self.descriptors()
            request = {'id':ticket,'worker_provenance':self.worker.get('provenance',{}),'cases':[descriptors[t,profile] for t in sorted(tests)]}
            self.save(ticket, {'selection':selection,'request':request,'state':'queued','worker_fingerprint':sha256(canonical(self.config)),'version':1})
        return {'id':ticket,'state':'queued'}

    def job(self, ticket):
        return next((r['data'] for r in reversed(self.store.records()) if r['kind']=='annotation' and r['key']==[PREFIX+ticket]),None)

    def save(self, ticket, value):
        self.store.commit(PREFIX+ticket+':'+str(value['version']), [{'kind':'annotation','key':[PREFIX+ticket], 'version':value['version'],'data':value}])

    def advance(self, ticket):
        with self.lock:
            job = self.job(ticket)
            if not job or job['state'] in ('completed','error'): return
            try:
                if job.get('worker_fingerprint') != sha256(canonical(self.config)):
                    raise ValueError('Worker configuration changed; reconcile the original job before selecting a new worker')
                response = self.rpc({'action':'submit','job':job['request']})
                if response.get('state')=='completed':
                    self.collect(ticket, job, response)
                    return
                state = response.get('state')
                if state not in ('running','unknown','error'): raise ValueError('Invalid worker state')
                next_job = {**job,'state':state,'error':response.get('message')}
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                next_job = {**job,'state':'unknown','error':str(exc)}
            self.save(ticket,{**next_job,'version':job['version']+1})

    def collect(self, ticket, job, response):
        if response.get('id')!=ticket or response.get('request_sha256')!=sha256(canonical(job['request'])):
            raise ValueError('Worker response does not match submitted identity')
        if response.get('provenance') != job['request'].get('worker_provenance'):
            raise ValueError('Worker tool identity changed after prerequisite check')
        returned = response.get('cases',[])
        expected = {r['test']:r for r in job['request']['cases']}
        if len(returned)!=len(expected) or {r['test'] for r in returned} != expected.keys(): raise ValueError('Worker case set mismatch')
        batch = Batch(); passed=sum(item['result'].get('outcome')=='pass' for item in returned)
        batch.add('campaign',[CAMPAIGN],{'label':'RISC-V verification submissions','group':'riscv-remote'})
        batch.add('run',[CAMPAIGN,'web-'+ticket],{'label':'Remote RISC-V '+ticket[:8],'state':'completed','totals':[len(returned),passed,len(returned)-passed],
            'compiler':str(response.get('provenance',{})), 'options':{'Profile':job['selection']['profile']}})
        for item in returned:
            test = item['test']; original = expected[test]
            if item.get('original_attempt')!=original['original_attempt']: raise ValueError('Original attempt identity mismatch')
            case = item['result']
            for field in ('source','coverage','march','abi','optimization','frontend_options'):
                if case.get(field)!=original['case'].get(field): raise ValueError('Returned case profile mismatch')
            ok = case.get('outcome')=='pass'
            key=[CAMPAIGN,'web-'+ticket,test,'original']
            batch.add('test',[CAMPAIGN,test],{'label':original['case']['source']})
            batch.add('attempt',key,{'label':original['case']['source'],'status':'passed' if ok else 'failed','category':'passed' if ok else 'inspection_only',
                'raw_tag':'SuccessExec' if ok else 'ScriptTestFailure','test_scope':original['profile'], 'preservation':'inspection_only',
                'provenance':{'source':'SSH verification worker','sha256':response['request_sha256']}})
            files={}
            for entry in item['files']:
                name=relative(entry['path']).as_posix()
                if name in files: raise ValueError('Duplicate returned artifact')
                raw=base64.b64decode(entry['data'],validate=True)
                if len(raw)>BINARY_LIMIT or sha256(raw)!=entry['sha256']: raise ValueError('Worker artifact failed verification')
                files[name]=raw
            source = files.get('source/' + original['case']['source'])
            if source is None or sha256(source) != original['source_sha256']:
                raise ValueError('Returned source does not match the captured submission')
            files['submission.json']=canonical(original)
            files['worker-provenance.json']=canonical({'tools':response.get('provenance',{}),'suite_sha256':response.get('suite_sha256')})
            batch.artifact(key,files,requirements=[{'name':'Execution recorded remotely; independent replay closure not qualified'}])
        self.store.commit('riscv-collection:'+ticket,batch.records,batch.objects)
        self.save(ticket,{**job,'state':'completed','version':job['version']+1})

    def recent(self):
        jobs=[(r['key'][0][len(PREFIX):],r['data']) for r in self.store.records() if r['kind']=='annotation' and r['key'][0].startswith(PREFIX)]
        return [{'id':ticket,'compiler':'RISC-V verification candidate','tests':j['selection']['tests'],'machine':'Verification computer (SSH)',
            'state':j['state'],'results':'/?run='+identity('run',[CAMPAIGN,'web-'+ticket]) if j['state']=='completed' else None,
            'totals':None,'slurm_job':None,'observed':None,'error':j.get('error')} for ticket,j in jobs]

    def poll(self):
        while not self.stop.wait(3):
            try: jobs = self.recent()
            except (OSError, ValueError): continue
            for job in jobs:
                if self.stop.is_set(): return
                if job['state'] not in ('completed','error'):
                    try: self.advance(job['id'])
                    except (OSError, ValueError): pass

    def resolve(self,path):
        if path=='/v1/riscv/probe': return Route(write=lambda _: self.probe(),json_body=True)
        if path=='/v1/riscv/submissions': return Route(read=lambda:{'jobs':self.recent()},write=self.submit,json_body=True)
        return None
