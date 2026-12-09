"""Worker lifecycle tests with compilation and process launch mocked."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch
from cti.riscv_worker import gateway, execute
from cti.store import sha256
from cti.records import canonical


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.config={'spool':str(self.root/'spool')}
        self.source=self.root/'suite';self.source.mkdir();(self.source/'a.c').write_bytes(b'int a;')
        self.job={'id':'b'*32,'cases':[{'test':'Regression/riscv/a.case','original_attempt':'1'*64,
            'source_sha256':sha256(b'int a;'),'case':{'source':'a.c','coverage':'compile'}}]}
    def test_duplicate_gateway_request_starts_only_one_remote_process(self):
        with patch('cti.riscv_worker.subprocess.Popen',return_value=SimpleNamespace(pid=123)) as launch, patch('cti.riscv_worker.os.kill'):
            a=gateway(self.root/'config',self.config,{'action':'submit','job':self.job})
            b=gateway(self.root/'config',self.config,{'action':'submit','job':self.job})
        self.assertEqual((a['state'],b['state']),('running','running'));launch.assert_called_once()
        changed={**self.job,'cases':[]}
        with self.assertRaises(ValueError):gateway(self.root/'config',self.config,{'action':'submit','job':changed})
    def test_collection_retains_original_source_and_digest_bound_output(self):
        directory=self.root/'job';directory.mkdir();(directory/'request.json').write_bytes(canonical(self.job))
        def compile(case,work):
            (work/'assembly.log').write_text('fixture only')
            return 'pass','unsupported'
        runner=SimpleNamespace(TESTSUITE=self.source,compile_source=compile)
        with patch('cti.riscv_worker.runner_for',return_value=(runner,{'fixture':True})):execute(self.config,directory)
        result=json.loads((directory/'response.json').read_bytes())
        self.assertEqual(result['state'],'completed')
        self.assertEqual(result['request_sha256'],sha256(canonical(self.job)))
        self.assertEqual((self.source/'a.c').read_bytes(),b'int a;')
        self.assertTrue((directory/'case-0/assembly.log').is_file())
    def test_changed_source_never_executes(self):
        directory=self.root/'job';directory.mkdir();(directory/'request.json').write_bytes(canonical(self.job))
        (self.source/'a.c').write_bytes(b'changed')
        runner=SimpleNamespace(TESTSUITE=self.source,compile_source=lambda *_:self.fail('must not execute'))
        with patch('cti.riscv_worker.runner_for',return_value=(runner,{})):execute(self.config,directory)
        self.assertEqual(json.loads((directory/'response.json').read_bytes())['state'],'error')

if __name__=='__main__':unittest.main()
