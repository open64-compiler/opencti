"""Catalog continuity and intent checks on temporary HTTP stores."""
import json
from pathlib import Path
import tempfile
import unittest
from cti.serve import make_server
from cti.store import Store
from validation.package_a.fixture import populate
from validation.phase1.test_local_service import HTTPHarness

class CatalogTests(HTTPHarness,unittest.TestCase):
    def test_demo_catalog_contains_retained_tests_and_blocks_unconfigured_worker(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);primary=Store.create(root/'main');archive=Store.create(root/'archive');demo=Store.create(root/'demo')
            populate(archive)
            readonly=self.start_server(make_server(0,archive.root))
            status,_,inventory=self.call(readonly,'GET','/v1/test-launch/catalog')
            self.assertEqual(status,200)
            self.assertTrue(inventory['data']['tests'])
            self.assertFalse(any(item['choices'] for item in inventory['data']['tests']))
            server=self.start_server(make_server(0,primary.root,overview_sources=[f'Archive={archive.root}'],demo_launch_state=demo.root))
            status,_,body=self.call(server,'GET','/v1/test-launch/catalog')
            self.assertEqual(status,200)
            offered={item['id'] for item in body['data']['tests']}
            from cti.catalog import Catalog
            required={item['test'] for item in Catalog(archive).items['attempt'].values()}
            self.assertTrue(required <= offered)
            self.assertEqual(body['data']['worker_status']['state'],'not_configured')
            self.assertEqual(self.call(server,'POST','/v1/riscv/probe',body='{}')[0],401)
            policy=server.intent_policy
            headers={'Authorization':'Bearer '+policy.browser_token,'Origin':policy.origin,'X-CTI-Intent':policy.browser_intent,'Content-Type':'application/json'}
            self.assertEqual(self.call(server,'POST','/v1/riscv/probe',headers,'{}')[2]['data']['state'],'not_configured')
            selection={'request_id':'a'*32,'machine':'riscv-ssh','compiler':'absent','tests':['missing'],'preset':'Suite defaults'}
            self.assertEqual(self.call(server,'POST','/v1/riscv/submissions',headers,json.dumps(selection))[0],409)

if __name__=='__main__':unittest.main()
