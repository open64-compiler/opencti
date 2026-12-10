import csv
import json
from pathlib import Path
import tempfile
import unittest
from cti.riscv_import import import_run
from cti.store import Store
from cti.catalog import Catalog

class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'run';self.source.mkdir()
        self.case=self.source/'cases'/'one';self.case.mkdir(parents=True)
        self.row=dict(id='one',opencti='Regression/riscv/one.case',opencti_status='ScriptTestFailure',evidence='cases/one',source='test.c',outcome='backend',coverage='compile',march='rv64gc',abi='lp64d',optimization='-O0')
        self.write()
    def write(self):
        with (self.source/'results.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=self.row.keys());w.writeheader();w.writerow(self.row)
        (self.case/'result.json').write_text(json.dumps({k:self.row[k] for k in ('source','outcome','coverage','march','abi','optimization')}))
        (self.case/'assembly.log').write_text('retained diagnostic\n')
    def test_snapshot_repeat_and_independent_evidence(self):
        before={p:p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        dest=self.root/'store';one=import_run(self.source,dest);store=Store(dest);records=store.records()
        self.assertEqual(import_run(self.source,dest),one);self.assertEqual(records,store.records())
        self.assertEqual({p:p.read_bytes() for p in before},before)
        (self.case/'assembly.log').unlink()
        catalog=Catalog(store);attempt=next(iter(catalog.items['attempt']))
        self.assertEqual(catalog.attempt_data(attempt,'preservation','')['session_available'],False)
        self.assertEqual(next(iter(catalog.items['attempt'].values()))['raw_tag'],'ScriptTestFailure')
    def test_escape_rejected_before_store_creation(self):
        self.row['evidence']='../outside';self.write()
        with self.assertRaises(ValueError):import_run(self.source,self.root/'store')
        self.assertFalse((self.root/'store').exists())
    def test_conflicting_receipt_rejected(self):
        (self.case/'result.json').write_text('{"outcome":"pass"}')
        with self.assertRaises(ValueError):import_run(self.source,self.root/'store')
    def test_new_snapshot_keeps_old_attempt(self):
        dest=self.root/'store';import_run(self.source,dest)
        (self.case/'assembly.log').write_text('new retained log\n')
        import_run(self.source,dest)
        self.assertEqual(len(Catalog(Store(dest)).items['attempt']),2)

if __name__=='__main__':unittest.main()
