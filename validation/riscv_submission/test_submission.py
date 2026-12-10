"""Synthetic SSH protocol checks only; no remote tools or compilers run."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cti.api import APIError
from cti.catalog import Catalog
from cti.ingest import Batch
from cti.execution_providers import SshProvider
from cti.riscv_jobs import RiscvJobs, CAMPAIGN
from cti.store import Store, sha256
from cti.records import canonical
from cti.test_launcher import TestLauncher


class SubmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Store.create(self.root/'local');self.source=Store.create(self.root/'evidence')
        b=Batch();self.test='Regression/riscv-gcc-regression/part01/a.case'
        self.case={'source':'gcc.target/riscv/a.c','coverage':'compile','march':'rv64gc','abi':'lp64d','optimization':'-O0','frontend_options':[],'outcome':'backend'}
        b.add('campaign',['original'],{'label':'Imported','group':'riscv-gcc'})
        b.add('run',['original','run'],{'label':'original','state':'completed','totals':[1,0,1]})
        b.add('test',['original',self.test],{'label':'gcc.target/riscv/a.c'})
        b.add('test',['original','NeverRun/case'],{'label':'Never run fixture'})
        b.add('attempt',['original','run',self.test,'original'],{'label':'gcc.target/riscv/a.c','status':'failed','raw_tag':'ScriptTestFailure'})
        b.artifact(['original','run',self.test,'original'],{'case/result.json':canonical(self.case),'source/'+self.case['source']:b'int main(){}'})
        self.source.commit('fixture',b.records,b.objects)
        self.original=self.source.records()
        self.service=RiscvJobs(self.store,[self.source]);self.addCleanup(self.service.close)

    def selection(self):
        profile=next(iter(self.service.descriptors().values()))['profile']
        return {'request_id':'a'*32,'machine':'riscv-ssh','compiler':profile,'tests':[self.test],'preset':'Suite defaults','optimization':'','flags':''}

    def ready(self, cases=None, state="checked"):
        self.service.config = {"label": "Fixture worker"}
        profile = self.selection()["compiler"]
        if cases is None:
            cases = {self.test: {"state": "eligible", "code": "source_match", "message": "Source matches."}}
        reply = {"connection": {"state": "connected", "code": "gateway_replied", "message": "SSH connected."},
                 "profile": {"state": state, "code": "profile_prerequisite", "message": "Check compiler."},
                 "cases": cases, "provenance": {"fixture": True}}
        with patch.object(self.service, "rpc", return_value=reply):
            self.service.probe(profile)

    def test_connected_gateway_with_missing_compiler_cannot_run(self):
        self.ready(state="blocked")
        catalog = self.service.catalog()
        self.assertEqual(catalog["worker"]["state"], "connected")
        self.assertEqual(catalog["compilers"][0]["status"]["state"], "blocked")
        self.assertEqual(catalog["choices"], {})
        with self.assertRaisesRegex(APIError, "Check compiler"):
            self.service.submit(self.selection())

    def test_profile_receipt_expires_at_submission(self):
        self.ready()
        selection = self.selection()
        self.service.checks[selection["compiler"]]["expires"] = 0
        with self.assertRaisesRegex(APIError, "expired"):
            self.service.submit(selection)

    def test_case_mismatch_does_not_disable_other_cases_in_profile(self):
        selection = self.selection()
        profile = selection["compiler"]
        original = self.service.descriptors()
        second = "Regression/riscv-gcc-regression/part01/b.case"
        other = {**original[self.test, profile], "test": second}
        checks = {self.test: {"state": "eligible", "code": "source_match", "message": "Source matches."},
                  second: {"state": "blocked", "code": "source_mismatch", "message": "Worker source differs."}}
        with patch.object(self.service, "descriptors", return_value={**original, (second, profile): other}):
            self.ready(checks)
            catalog = self.service.catalog()
            self.assertEqual(set(catalog["choices"]), {self.test})
            self.assertEqual(catalog["case_checks"][second][0]["code"], "source_mismatch")
            with self.assertRaisesRegex(APIError, "Worker source differs"):
                self.service.submit({**selection, "tests": [second]})
            self.assertEqual(self.service.submit(selection)["state"], "queued")

    def test_final_preflight_failure_creates_non_verdict_evidence(self):
        self.ready()
        selection = self.selection()
        ticket = selection["request_id"]
        self.service.submit(selection)
        job = self.service.job(ticket)
        response = {"id": ticket, "state": "preflight_failed", "message": "Worker tools changed.",
                    "request_sha256": sha256(canonical(job["request"]))}
        with patch.object(self.service, "rpc", return_value=response) as rpc:
            self.service.advance(ticket)
            self.service.advance(ticket)
        rpc.assert_called_once()
        self.assertEqual(self.service.job(ticket)["state"], "preflight_failed")
        self.assertIsNotNone(self.service.recent()[0]["results"])
        catalog = Catalog(self.store)
        attempt, = catalog.items["attempt"].values()
        self.assertEqual(attempt["status"], "unrun")
        entries = {entry["path"] for entry in catalog.manifests[attempt["id"]]["entries"]}
        self.assertIn("preflight.json", entries)
        self.assertEqual(self.source.records(), self.original)

    def test_demo_includes_all_retained_identities_but_does_not_grant_execution(self):
        launch=TestLauncher(self.root,self.store,[self.source],{},demo=True,riscv=self.service);self.addCleanup(launch.close)
        entries={r['id']:r for r in launch.catalog()['tests']}
        self.assertTrue({self.test,'NeverRun/case'} <= entries.keys())
        self.assertEqual(entries[self.test]['choices'],[])
        self.assertIn('SSH',entries[self.test]['availability'])
        self.assertEqual(entries[self.test]['label'],'gcc.target/riscv/a.c')
        with self.assertRaises(APIError):self.service.submit(self.selection())

    def test_ssh_disconnect_reuses_durable_identity_and_never_executes_locally(self):
        self.ready();selection=self.selection();self.service.submit(selection)
        self.assertEqual(self.service.submit(selection)['id'],selection['request_id'])
        with patch.object(self.service,'rpc',side_effect=OSError('disconnected')):self.service.advance(selection['request_id'])
        self.assertEqual(self.service.job(selection['request_id'])['state'],'unknown')
        child, = SshProvider(self.service, False).query(selection["request_id"])["children"]
        self.assertEqual(child["lifecycle"]["submission"], "uncertain")
        with patch.object(self.service,'rpc',return_value={'state':'running'}) as rpc:self.service.advance(selection['request_id'])
        self.assertEqual(rpc.call_args.args[0]['job']['id'],selection['request_id'])
        self.assertEqual(self.source.records(),self.original)

    def test_browser_cannot_override_remote_recipe_and_ssh_receives_only_identity(self):
        self.ready()
        selection = self.selection()
        for override in ({"argv": ["unexpected"]}, {"flags": "-g"}, {"worker": "other"}):
            with self.assertRaises(APIError):
                self.service.submit({**selection, **override})
        self.assertIsNone(self.service.job(selection["request_id"]))
        self.service.submit(selection)
        stored = self.service.job(selection["request_id"])
        self.assertEqual(set(stored["request"]["cases"][0]),
                         {"test", "profile", "original_attempt", "recipe_sha256"})
        self.assertEqual(stored["descriptors"][0]["case"], self.case)

    def test_common_ssh_queries_are_read_only_and_cancellation_is_explicitly_unsupported(self):
        self.ready()
        provider = SshProvider(self.service, False)
        selection = self.selection()
        with patch.object(self.service, "rpc") as rpc:
            job = provider.submit(selection)
            self.assertEqual(provider.query(job["id"]), job)
            self.assertEqual(provider.collect(job["id"])["state"], "pending")
            with self.assertRaises(APIError) as rejected:
                provider.cancel(job["id"])
        rpc.assert_not_called()
        self.assertEqual(rejected.exception.code, "cancellation_unsupported")
        self.assertFalse(provider.capabilities()["operations"]["cancel"])
        self.assertEqual(self.service.job(job["id"])["state"], "queued")

    def test_verified_collection_creates_new_attempt_and_retry_is_safe(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['descriptors'][0];data=b'new compiler evidence'
        response={'id':s['request_id'],'state':'completed','provenance':{'fixture':True},'request_sha256':sha256(canonical(job['request'])),
                  'cases':[{'test':self.test,'original_attempt':original['original_attempt'],'result':{**self.case,'outcome':'pass'},
                            'files':[{'path':'assembly.log','data':base64.b64encode(data).decode(),'sha256':sha256(data)},
                                     {'path':'source/'+self.case['source'],'data':base64.b64encode(b'int main(){}').decode(),'sha256':sha256(b'int main(){}')}]}]}
        with patch.object(self.service,'rpc',return_value=response):self.service.advance(s['request_id'])
        records=self.store.records()
        self.service.advance(s['request_id'])
        self.assertEqual(records,self.store.records())
        self.assertEqual(self.source.records(),self.original)
        run=next(iter(Catalog(self.store).items['run'].values()));self.assertEqual(run['totals'],[1,1,0])
        provider = SshProvider(self.service, False)
        with patch.object(self.service, "rpc") as rpc:
            receipt = provider.collect(s["request_id"])
            self.assertEqual(provider.query(s["request_id"])["state"], "completed")
        rpc.assert_not_called()
        self.assertEqual(receipt["state"], "verified")
        attempt = receipt["children"][0]["attempts"][0]
        self.assertIn(attempt["attempt_id"], attempt["artifacts"])
        evidence = Catalog(self.store).attempt_data(attempt["attempt_id"], "preservation", "")["evidence"]
        self.assertEqual(evidence["replay"], "inspection_only")
        self.assertEqual(evidence["context"]["sources"]["state"], "recorded")
        self.assertEqual(evidence["context"]["environment"]["state"], "unrecorded")
        _, history = self.store.history()
        published, = [entry for entry, _ in history if entry["transaction_id"] == "riscv-collection:" + s["request_id"]]
        self.assertEqual({row["kind"] for row in published["records"]} & {"manifest", "annotation"},
                         {"manifest", "annotation"})


    def test_corrupt_collection_is_not_published(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['descriptors'][0]
        response={'id':s['request_id'],'state':'completed','provenance':{'fixture':True},'request_sha256':sha256(canonical(job['request'])),
                  'cases':[{'test':self.test,'original_attempt':original['original_attempt'],'result':self.case,
                            'files':[{'path':'assembly.log','data':'YWJj','sha256':'0'*64}]}]}
        with patch.object(self.service,'rpc',return_value=response):self.service.advance(s['request_id'])
        self.assertEqual(self.service.job(s['request_id'])['state'],'unknown')
        child, = SshProvider(self.service, False).query(s["request_id"])["children"]
        self.assertEqual(child["lifecycle"], {"submission": "accepted", "execution": "completed",
                                             "transfer": "retrying", "publication": "pending", "reservation_id": None})
        self.assertEqual(Catalog(self.store).items['run'],{})

        restored = RiscvJobs(self.store, [self.source])
        self.addCleanup(restored.close)
        restored.config = self.service.config
        raw = b"int main(){}"
        response["cases"][0]["files"] = [{
            "path": "source/" + self.case["source"], "data": base64.b64encode(raw).decode(),
            "sha256": sha256(raw),
        }]
        with patch.object(restored, "rpc", return_value=response) as rpc:
            restored.advance(s["request_id"])
            restored.advance(s["request_id"])
        rpc.assert_called_once_with({"action": "submit", "job": job["request"]})
        provider = SshProvider(restored, False)
        published, = provider.query(s["request_id"])["children"]
        self.assertEqual(published["lifecycle"]["publication"], "verified")
        self.assertEqual(self.source.records(), self.original)

    def test_self_consistent_changed_source_is_not_published(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['descriptors'][0]
        raw=b'changed source'
        response={'id':s['request_id'],'state':'completed','provenance':{'fixture':True},'request_sha256':sha256(canonical(job['request'])),
                  'cases':[{'test':self.test,'original_attempt':original['original_attempt'],'result':self.case,
                            'files':[{'path':'source/'+self.case['source'],'data':base64.b64encode(raw).decode(),'sha256':sha256(raw)}]}]}
        with patch.object(self.service,'rpc',return_value=response):self.service.advance(s['request_id'])
        self.assertEqual(self.service.job(s['request_id'])['state'],'unknown')
        self.assertEqual(Catalog(self.store).items['run'],{})
        self.assertEqual(self.source.records(),self.original)

if __name__=='__main__':unittest.main()
