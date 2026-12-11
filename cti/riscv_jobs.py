"""Durable SSH-only RISC-V submissions; original imported records are read-only."""
import base64
from contextlib import contextmanager
import fcntl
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
from .riscv_import import profile_fields, relative
from .riscv_recipes import CASE_FIELDS, profile_id, recipe, reference
from .store import sha256
from .worker_checks import check

PREFIX = 'riscv-ssh-job:'
CAMPAIGN = 'riscv-ssh-submissions'
LIMIT = 64 * 1024 * 1024
CHECK_TTL = 300
TERMINAL = {'completed', 'error', 'preflight_failed'}


def retained_descriptors(catalog):
    cases = {}
    campaigns = {row["key"][0] for row in catalog.records
                 if row["kind"] == "campaign" and row["data"].get("group") == "riscv-gcc"}
    for record in catalog.records:
        if record["kind"] != "attempt" or record["key"][0] not in campaigns:
            continue
        key = record["key"]
        attempt = identity("attempt", key)
        entries = {entry["path"]: entry["sha256"] for entry in catalog.manifests.get(attempt, {}).get("entries", [])}
        if not entries.get("case/result.json"):
            continue
        try:
            case = json.loads(catalog.store.read_object(entries["case/result.json"], BINARY_LIMIT))
            source_digest = entries.get("source/" + case["source"])
        except (OSError, ValueError, KeyError, TypeError):
            # The catalog still shows the retained test without an execution binding.
            continue
        profile = profile_id(case)
        cases[key[2], profile] = {"case": case, "source_sha256": source_digest, "original_attempt": attempt,
                                  "profile": profile, "test": key[2]}
    return cases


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
        self.worker = check('not_configured', 'worker_unconfigured', 'SSH worker not configured. Set up the verification computer connection.')
        self.checks = {}
        self.stop = Event()
        self.lock = Lock()
        self.probe_lock = Lock()
        if self.config:
            self.worker = check('unchecked', 'connection_unchecked', 'SSH connection has not been checked.')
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
        if response.get('error') and request['action'] != 'probe': raise ValueError(response['error'])
        return response

    def probe(self, profile=None):
        if not self.config:
            return self.worker
        selected = {test: spec for (test, key), spec in self.descriptors().items()
                    if key == profile and spec["source_sha256"] and self.recipe_status(spec) is None} if profile else {}
        if profile is not None and not selected:
            raise APIError(400, "unknown_profile", "Select a retained profile with captured source files.")
        with self.probe_lock:
            request = {"action": "probe"}
            profile_check, cases, provenance = None, {}, None
            try:
                if selected:
                    fields = profile_fields(next(iter(selected.values()))["case"])
                    pending = [reference(spec) for spec in selected.values()]
                    batches = [pending[i:i + 128] for i in range(0, len(pending), 128)]
                else:
                    batches = [None]
                for batch in batches:
                    response = self.rpc(request if batch is None else
                                        {**request, "profile": fields, "cases": batch})
                    self.worker = response.get("connection", check(
                        "connected", "gateway_replied", "SSH gateway connected."))
                    if "connection" not in response:
                        profile_check = check("blocked", "gateway_protocol",
                            response.get("error", "Update the SSH worker to support profile and source checks."))
                        self.worker = check("connected", "gateway_protocol", profile_check["message"])
                        self.checks.clear()
                        break
                    if batch is None:
                        break
                    profile_check = response["profile"]
                    if profile_check["state"] != "checked":
                        break
                    if provenance is not None and provenance != response["provenance"]:
                        profile_check = check("blocked", "profile_changed", "Worker tools changed during the check. Check again.")
                        break
                    provenance = response["provenance"]
                    if set(response["cases"]) != {item["test"] for item in batch}:
                        profile_check = check("blocked", "gateway_protocol", "Worker returned the wrong case set.")
                        break
                    cases.update(response["cases"])
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                self.worker = check("unreachable", "gateway_unavailable", str(exc))
                self.checks.clear()
                return self.worker
            if profile is not None:
                self.checks[profile] = {"status": profile_check, "cases": cases, "provenance": provenance,
                    "fingerprints": {test: sha256(canonical(spec)) for test, spec in selected.items()},
                    "expires": time.monotonic() + CHECK_TTL}
            return {**self.worker, "profile": profile_check}

    def profile_status(self, receipt):
        if self.worker["state"] != "connected":
            return self.worker
        if receipt is None:
            return check("unchecked", "profile_unchecked", "Check prerequisites for the selected profile.")
        if receipt["expires"] <= time.monotonic():
            return check("stale", "profile_expired", "Profile and source checks expired. Check again.")
        return receipt["status"]

    @staticmethod
    def recipe_status(spec):
        try:
            recipe(spec)
        except (KeyError, TypeError, ValueError) as exc:
            return check("blocked", "unsupported_recipe", str(exc))
        return None

    def eligibility(self, spec, receipt):
        if not spec["source_sha256"]:
            return check("blocked", "capture_missing", "No retained source snapshot. Reimport with the matching suite.")
        status = self.recipe_status(spec) or self.profile_status(receipt)
        if status["state"] != "checked":
            return status
        test = spec["test"]
        if receipt["fingerprints"].get(test) != sha256(canonical(spec)):
            return check("unchecked", "case_changed", "Retained case changed. Check worker prerequisites again.")
        return receipt["cases"][test]

    def descriptors(self):
        cases = {}
        for source in self.sources:
            try:
                catalog = Catalog(source)
            except (OSError, ValueError):
                continue
            cases.update(retained_descriptors(catalog))
        return cases

    def catalog(self):
        descriptors = self.descriptors()
        choices, compilers, availability, case_checks = {}, {}, {}, {}
        for (test, profile), spec in descriptors.items():
            receipt = self.checks.get(profile)
            if spec["source_sha256"] and self.recipe_status(spec) is None:
                label = "Verification candidate · " + " / ".join(map(str, profile_fields(spec["case"])))
                compilers[profile] = {"machine": self.machine_id, "id": profile, "label": label,
                                      "status": self.profile_status(receipt)}
            status = self.eligibility(spec, receipt)
            case_checks.setdefault(test, []).append({"machine": self.machine_id, "compiler": profile, **status})
            availability.setdefault(test, status["message"])
            if status["state"] == "eligible":
                choices.setdefault(test, []).append({"machine": self.machine_id, "compiler": profile,
                                                       "preset": DEFAULT_PRESET, "editable": False})
        worker = self.worker
        return {
            "machines": [{"id": self.machine_id,
                          "label": (self.config or {}).get("label", "RISC-V verification computer"),
                          "platform": "RISC-V GCC verification", "status": worker,
                          "unavailable": "No retained RISC-V recipe matches this test and profile.",
                          "probe_url": "/v1/riscv/probe", "submission_url": "/v1/riscv/submissions"}],
            "choices": choices,
            "compilers": list(compilers.values()),
            "case_checks": case_checks,
            "availability": availability,
            "worker": worker,
        }

    @contextmanager
    def locked_jobs(self):
        with self.lock, (self.store.root / ".riscv-ssh-jobs.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def submit(self, body):
        if set(body)-{'request_id','machine','compiler','tests','preset','optimization','flags'}: raise APIError(400,'invalid_job','Unexpected job fields')
        ticket, tests, profile = body.get('request_id'), body.get('tests'), body.get('compiler')
        if (not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket) or not isinstance(tests,list)
                or not 1<=len(tests)<=40 or any(not isinstance(t,str) for t in tests) or len(set(tests))!=len(tests)
                or not isinstance(profile,str) or body.get('machine')!=self.machine_id or body.get('optimization', '') != '' or body.get('flags', '') != ''
                or body.get('preset',DEFAULT_PRESET)!=DEFAULT_PRESET): raise APIError(400,'invalid_job','Choose 1–40 RISC-V cases with their fixed profile')
        with self.locked_jobs():
            previous = self.job(ticket)
            selection = {'tests':sorted(tests),'profile':profile}
            if previous:
                if previous['selection'] != selection: raise APIError(409,'request_changed','Submission identity already has different tests')
                return {'id':ticket,'state':previous['state']}
            descriptors = self.descriptors()
            receipt = self.checks.get(profile)
            items = []
            for test in sorted(tests):
                spec = descriptors.get((test, profile))
                if spec is None:
                    raise APIError(409, "worker_unavailable", "The retained test is unavailable for this profile.")
                status = self.eligibility(spec, receipt)
                if status["state"] != "eligible":
                    raise APIError(409, status["code"], f'{test}: {status["message"]}')
                items.append(spec)
            request = {"id": ticket, "worker_provenance": receipt["provenance"],
                       "cases": [reference(item) for item in items]}
            self.save(ticket, {"selection": selection, "request": request, "descriptors": items, "state": "queued",
                               "worker_fingerprint": sha256(canonical(self.config)), "version": 1})
        return {'id':ticket,'state':'queued'}

    def job(self, ticket, records=None):
        records = self.store.records() if records is None else records
        return next((r["data"] for r in reversed(records)
                     if r["kind"] == "annotation" and r["key"] == [PREFIX + ticket]), None)

    @staticmethod
    def job_record(ticket, value):
        return {"kind": "annotation", "key": [PREFIX + ticket], "version": value["version"], "data": value}

    def save(self, ticket, value):
        self.store.commit(PREFIX + ticket + ":" + str(value["version"]), [self.job_record(ticket, value)])

    def recover_publication(self, ticket, job, records):
        # Earlier versions committed the evidence before updating the job.
        # A matching committed result is sufficient to repair that receipt locally.
        run_key = [CAMPAIGN, "web-" + ticket]
        attempts = {tuple(record["key"]): record["data"] for record in records
                    if record["kind"] == "attempt" and record["key"][:2] == run_key}
        manifests = {tuple(record["key"]): record["data"] for record in records
                     if record["kind"] == "manifest" and record["key"][:2] == run_key}
        keys = [(*run_key, test, "original") for test in job["selection"]["tests"]]
        digest = sha256(canonical(job["request"]))
        if not all(attempts.get(key, {}).get("provenance", {}).get("sha256") == digest
                   and manifests.get(key, {}).get("state") == "verified" for key in keys):
            return False
        preflight = all(attempts[key]["status"] == "unrun" for key in keys)
        final = "preflight_failed" if preflight else "completed"
        self.save(ticket, {**job, "state": final, "remote_execution": final,
                           "transfer": "verified", "version": job["version"] + 1})
        return True

    def advance(self, ticket):
        with self.locked_jobs():
            records = self.store.records()
            job = self.job(ticket, records)
            if not job or job['state'] in TERMINAL:
                return
            if self.recover_publication(ticket, job, records):
                return
            try:
                if job.get('worker_fingerprint') != sha256(canonical(self.config)):
                    raise ValueError('Worker configuration changed; reconcile the original job before selecting a new worker')
                response = self.rpc({'action':'submit','job':job['request']})
                state = response.get("state")
                previous = job.get("remote_execution")
                if previous in {"completed", "preflight_failed"} and state != previous:
                    raise ValueError("Worker response disagrees with the retained terminal observation")
                if state in {"completed", "preflight_failed"}:
                    if response.get("id") != ticket or response.get("request_sha256") != sha256(canonical(job["request"])):
                        raise ValueError("Worker response does not match submitted identity")
                    if state == "completed" and response.get("provenance") != job["request"].get("worker_provenance"):
                        raise ValueError("Worker tool identity changed after prerequisite check")
                    intent = {**job, "state": "collecting", "remote_execution": state, "transfer": "verifying"}
                    if intent != job:
                        updated = {**intent, "version": job["version"] + 1}
                        self.save(ticket, updated)
                        job = updated
                    collector = self.collect if state == "completed" else self.collect_preflight
                    collector(ticket, job, response)
                    return
                if state not in {"preflighting", "running", "unknown", "error"}:
                    raise ValueError("Invalid worker state")
                execution = previous if state == "unknown" else state
                next_job = {**job, "state": state, "remote_execution": execution, "error": response.get("message")}
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                next_job = {**job, "state": "unknown", "error": str(exc)}
                if job.get("remote_execution") in {"completed", "preflight_failed"}:
                    next_job["transfer"] = "retrying"
            if next_job != job:
                self.save(ticket, {**next_job, "version": job["version"] + 1})

    def collect(self, ticket, job, response):
        if response.get('id')!=ticket or response.get('request_sha256')!=sha256(canonical(job['request'])):
            raise ValueError('Worker response does not match submitted identity')
        if response.get('provenance') != job['request'].get('worker_provenance'):
            raise ValueError('Worker tool identity changed after prerequisite check')
        returned = response.get('cases',[])
        expected = {r['test']:r for r in job.get('descriptors', job['request']['cases'])}
        if len(returned)!=len(expected) or {r['test'] for r in returned} != expected.keys(): raise ValueError('Worker case set mismatch')
        batch = Batch(); passed=sum(item['result'].get('outcome')=='pass' for item in returned)
        batch.add('campaign',[CAMPAIGN],{'label':'RISC-V verification submissions','group':'riscv-remote'})
        batch.add('run',[CAMPAIGN,'web-'+ticket],{'label':'Remote RISC-V '+ticket[:8],'state':'completed','totals':[len(returned),passed,len(returned)-passed],
            'compiler':str(response.get('provenance',{})), 'options':{'Profile':job['selection']['profile']}})
        for item in returned:
            test = item['test']; original = expected[test]
            if item.get('original_attempt')!=original['original_attempt']: raise ValueError('Original attempt identity mismatch')
            case = item['result']
            if any(case.get(field) != original['case'].get(field) for field in CASE_FIELDS):
                raise ValueError('Returned recipe does not match the submitted case')
            ok = case.get('outcome')=='pass'
            key=[CAMPAIGN,'web-'+ticket,test,'original']
            batch.add('test',[CAMPAIGN,test],{'label':original['case']['source']})
            batch.add('attempt',key,{'label':original['case']['source'],'status':'passed' if ok else 'failed','category':'passed' if ok else 'inspection_only',
                'raw_tag':'SuccessExec' if ok else 'ScriptTestFailure','test_scope':original['profile'], 'preservation':'inspection_only',
                'harness': 'riscv-regression',
                'rerun_of_attempt': original['original_attempt'],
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
        batch.records.append(self.job_record(ticket, {**job, "state": "completed", "transfer": "verified",
                                                      "error": None, "version": job["version"] + 1}))
        self.store.commit("riscv-collection:" + ticket, batch.records, batch.objects)

    def collect_preflight(self, ticket, job, response):
        if response.get("id") != ticket or response.get("request_sha256") != sha256(canonical(job["request"])):
            raise ValueError("Preflight receipt does not match the submitted request.")
        message = response.get("message")
        if not isinstance(message, str) or not 1 <= len(message) <= 2048:
            raise ValueError("Invalid preflight diagnostics.")
        batch = Batch()
        batch.add("campaign", [CAMPAIGN], {"label": "RISC-V verification submissions", "group": "riscv-remote"})
        run = [CAMPAIGN, "web-" + ticket]
        batch.add("run", run, {"label": "Remote RISC-V " + ticket[:8], "state": "incomplete",
                               "options": {"Profile": job["selection"]["profile"]}})
        for item in job.get("descriptors", job["request"]["cases"]):
            test = item["test"]
            label = item["case"]["source"]
            key = [*run, test, "original"]
            batch.add("test", [CAMPAIGN, test], {"label": label})
            batch.add("attempt", key, {"label": label, "status": "unrun", "category": "inspection_only",
                "preservation": "inspection_only", "test_scope": item["profile"], "harness": "riscv-regression",
                "rerun_of_attempt": item["original_attempt"],
                "provenance": {"source": "SSH worker preflight", "sha256": response["request_sha256"]}})
            batch.artifact(key, {"preflight.json": canonical(response), "submission.json": canonical(item)},
                           requirements=[{"name": "Preflight failed before the compiler started"}])
        batch.records.append(self.job_record(ticket, {**job, "state": "preflight_failed", "transfer": "verified",
                                                      "error": message, "version": job["version"] + 1}))
        self.store.commit("riscv-collection:" + ticket, batch.records, batch.objects)

    def recent(self):
        jobs = {r["key"][0][len(PREFIX):]: r["data"] for r in self.store.records()
                if r["kind"] == "annotation" and r["key"][0].startswith(PREFIX)}
        return [{"id": ticket, "compiler": "RISC-V verification candidate", "tests": job["selection"]["tests"],
                 "machine": "Verification computer (SSH)", "state": job["state"],
                 "results": "/?run=" + identity("run", [CAMPAIGN, "web-" + ticket])
                            if job["state"] in {"completed", "preflight_failed"} else None,
                 "totals": None, "slurm_job": None, "observed": None, "error": job.get("error")}
                for ticket, job in reversed(jobs.items())]

    def poll(self):
        while not self.stop.wait(3):
            try: jobs = self.recent()
            except (OSError, ValueError): continue
            for job in jobs:
                if self.stop.is_set(): return
                if job['state'] not in TERMINAL:
                    try: self.advance(job['id'])
                    except (OSError, ValueError): pass

    def probe_request(self, body):
        profile = body.get("compiler")
        if set(body) - {"compiler"} or (profile is not None and not isinstance(profile, str)):
            raise APIError(400, "invalid_probe", "Choose a compiler profile to check.")
        return self.probe(profile)

    def resolve(self,path):
        if path=='/v1/riscv/probe': return Route(write=self.probe_request,json_body=True)
        if path=='/v1/riscv/submissions': return Route(read=lambda:{'jobs':self.recent()},write=self.submit,json_body=True)
        return None
