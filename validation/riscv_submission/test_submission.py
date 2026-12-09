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

    def ready(self):
        self.service.config={'label':'Fixture worker'}
        with patch.object(self.service,'rpc',return_value={'state':'ready','provenance':{'fixture':True}}):self.service.probe()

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
        with patch.object(self.service,'rpc',return_value={'state':'running'}) as rpc:self.service.advance(selection['request_id'])
        self.assertEqual(rpc.call_args.args[0]['job']['id'],selection['request_id'])
        self.assertEqual(self.source.records(),self.original)

    def test_verified_collection_creates_new_attempt_and_retry_is_safe(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['request']['cases'][0];data=b'new compiler evidence'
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

    def test_corrupt_collection_is_not_published(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['request']['cases'][0]
        response={'id':s['request_id'],'state':'completed','provenance':{'fixture':True},'request_sha256':sha256(canonical(job['request'])),
                  'cases':[{'test':self.test,'original_attempt':original['original_attempt'],'result':self.case,
                            'files':[{'path':'assembly.log','data':'YWJj','sha256':'0'*64}]}]}
        with patch.object(self.service,'rpc',return_value=response):self.service.advance(s['request_id'])
        self.assertEqual(self.service.job(s['request_id'])['state'],'unknown')
        self.assertEqual(Catalog(self.store).items['run'],{})

    def test_self_consistent_changed_source_is_not_published(self):
        self.ready();s=self.selection();self.service.submit(s)
        job=self.service.job(s['request_id']);original=job['request']['cases'][0]
        raw=b'changed source'
        response={'id':s['request_id'],'state':'completed','provenance':{'fixture':True},'request_sha256':sha256(canonical(job['request'])),
                  'cases':[{'test':self.test,'original_attempt':original['original_attempt'],'result':self.case,
                            'files':[{'path':'source/'+self.case['source'],'data':base64.b64encode(raw).decode(),'sha256':sha256(raw)}]}]}
        with patch.object(self.service,'rpc',return_value=response):self.service.advance(s['request_id'])
        self.assertEqual(self.service.job(s['request_id'])['state'],'unknown')
        self.assertEqual(Catalog(self.store).items['run'],{})
        self.assertEqual(self.source.records(),self.original)

if __name__=='__main__':unittest.main()
