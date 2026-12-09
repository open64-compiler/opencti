"""Source/API contract checks only; no compiler, Docker or debugger execution."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import unittest

from cti.api import APIError
from cti.catalog import Catalog
from cti.ingest import import_phase0
from cti.presentation import run_presentation
from cti.run_matrix import render_matrix
from cti.serve import legacy_dashboard_url, make_server
from cti.store import Store
from validation.package_a.fixture import FIXTURE, populate
from validation.phase1.test_local_service import HTTPHarness


class ContinuityTests(HTTPHarness, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.create(self.root / 'state')
        self.ids = populate(self.store)
        self.original = self.store.records()

    def raw(self, server, path, headers=None):
        with closing(HTTPConnection(*server.server_address, timeout=4)) as conn:
            conn.request('GET', path, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def test_matrix_counts_filters_expected_rejection_and_notes_are_frozen(self):
        catalog = Catalog(self.store)
        run = catalog.items['run'][self.ids['run']]
        self.assertEqual(run['presentation']['totals'], [5, 1, 4])
        self.assertTrue(run['presentation']['complete'])
        rows = list(catalog.ordered_attempts())
        selected = [row for row in rows if row['run_id'] == self.ids['run']]
        self.assertEqual(sum(row['status'] == 'failed' for row in selected), 4)
        self.assertEqual(sum(row.get('annotated_known', False) for row in selected), 1)
        expected = catalog.items['attempt'][self.ids['attempts']['negative.c']]
        self.assertEqual((expected['status'], expected['expected_rejection']), ('passed', True))
        server = self.start_server(make_server(0, self.store.root))
        _, _, body = self.call(server, 'GET', '/v1/attempts?run=' + self.ids['run'] + '&include=failed')
        self.assertEqual(body['data']['total'], 4)
        note = '/v1/attempts/' + self.ids['attempts']['known.c'] + '/annotation'
        _, _, body = self.call(server, 'GET', note)
        self.assertEqual([n['version'] for n in body['data']['recent_edits']], [2, 1])
        self.assertEqual(self.store.records(), self.original)

    def test_all_nonfinal_or_invalid_totals_are_explicit_and_not_green(self):
        spec = json.loads(FIXTURE.read_text())
        for case in spec['nonfinal']:
            with self.subTest(case=case):
                presentation = run_presentation({'state': case['state'], 'totals': [1, 1, 0]})
                self.assertEqual(presentation['label'], case['label'])
                self.assertIsNone(presentation['totals'])
                self.assertFalse(presentation['complete'])
        for totals in ([5, 5, 2], [True, 1, 0], [-1, 1, 0], None, '5/1/4'):
            self.assertFalse(run_presentation({'state': 'completed', 'totals': totals})['complete'])
        self.assertFalse(run_presentation({'state': {'invalid': 'metadata'}, 'totals': [1, 1, 0]})['complete'])
        catalog = Catalog(self.store)
        template = '<!-- matrix-views --><!-- matrix -->'
        rendered = render_matrix(template, [('Fixture', lambda: catalog)])
        self.assertEqual(rendered.count('class="with-failures"'), 3)
        self.assertIn('0</span> / 3', rendered)
        self.assertIn('test_group=Regression%2FContinuity%2FExecution', rendered)
        self.assertNotIn('class="all-passed"', rendered)
        self.assertIn('Needs reconciliation', rendered)
        self.assertIn('/?run=' + self.ids['run'], rendered)

    def test_one_unavailable_store_does_not_hide_other_results(self):
        def unavailable():
            raise APIError(503, 'store_unavailable', 'The committed results could not be verified')
        catalog = Catalog(self.store)
        html = render_matrix('<!-- matrix -->', [('Broken <site>', unavailable), ('Fixture', lambda: catalog)])
        self.assertIn('Broken &lt;site&gt; is unavailable', html)
        self.assertIn('/sources/1/?run=' + self.ids['run'], html)
        self.assertIn('1</span> / 5', html)
        only_bad = render_matrix('<!-- matrix -->', [('Broken', unavailable)])
        self.assertIn('No available results stores', only_bad)

    def test_artifact_head_tail_empty_baseline_and_unavailable_replay(self):
        server = self.start_server(make_server(0, self.store.root))
        path = '/v1/artifacts/' + self.ids['log']
        status, headers, head = self.raw(server, path, {'Range': 'bytes=0-65535'})
        self.assertEqual(status, 206)
        self.assertEqual(len(head), 65536)
        self.assertTrue(head.startswith(b'BEGIN original'))
        self.assertTrue(headers['Content-Range'].startswith('bytes 0-65535/'))
        self.assertGreater(int(headers['Content-Range'].split('/')[1]), 65536)
        _, _, tail = self.raw(server, path, {'Range': 'bytes=-65536'})
        self.assertTrue(tail.endswith(b'</script>\n'))
        status, _, baseline = self.raw(server, '/v1/artifacts/' + self.ids['baseline'])
        self.assertEqual((status, baseline), (200, b'expected original baseline\n'))
        attempt = self.ids['attempts']['compare.c']
        entries = Catalog(self.store).attempt_data(attempt, 'artifacts', '')['entries']
        empty = next(entry['sha256'] for entry in entries if entry['path'] == 'empty.log')
        self.assertEqual(self.raw(server, '/v1/artifacts/' + empty, {'Range': 'bytes=0-65535'})[0], 416)
        _, _, preservation = self.call(server, 'GET', f'/v1/attempts/{attempt}/preservation')
        self.assertFalse(preservation['data']['session_available'])
        self.assertTrue(preservation['data']['requirements'])
        self.assertEqual(self.store.records(), self.original)

    def test_live_store_verification_failure_keeps_other_store_browsable(self):
        other = self.store.export(self.root / 'secondary')
        server = self.start_server(make_server(0, self.store.root, overview_sources=[f'Healthy archive={other.root}']))
        (self.store.root / 'head.json').write_text('{"invalid":"head"}')
        for path in ('/run-matrix', '/all-tests'):
            status, _, body = self.raw(server, path)
            self.assertEqual(status, 200)
            self.assertIn(b'Current store is unavailable', body)
            self.assertIn(b'Healthy archive', body)
            self.assertIn(b'/sources/1/?run=', body)
        attempt = '/v1/attempts/' + self.ids['attempts']['compile.c']
        self.assertEqual(self.call(server, 'GET', attempt)[0], 503)
        self.assertEqual(self.call(server, 'GET', '/sources/1' + attempt)[0], 200)

    def test_corrupted_object_does_not_erase_attempt_metadata(self):
        server = self.start_server(make_server(0, self.store.root))
        self.store.object_file(self.ids['log']).write_bytes(b'corrupt fixture object')
        status, _, body = self.call(server, 'GET', '/v1/artifacts/' + self.ids['log'])
        self.assertEqual((status, body['error']['code']), (409, 'artifact_unavailable'))
        status, _, body = self.call(server, 'GET', '/v1/attempts/' + self.ids['attempts']['compare.c'])
        self.assertEqual((status, body['data']['raw_tag']), (200, 'DiffPgmOut'))

    def test_opt_in_legacy_link_is_explicit_and_primary_store_only(self):
        other = self.store.export(self.root / 'secondary')
        site = 'https://cti.example/organization/'
        server = self.start_server(make_server(0, self.store.root, legacy_url=site,
                                              overview_sources=[f'Other scope={other.root}']))
        self.assertIn(b'Open configured legacy dashboard', self.raw(server, '/')[2])
        self.assertIn(site.encode(), self.raw(server, '/')[2])
        self.assertNotIn(site.encode(), self.raw(server, '/sources/1/')[2])
        for invalid in ('javascript:alert(1)', 'https://user:secret@cti.example/',
                        'https://cti.example/?command=run', 'https://cti.example/#test',
                        'https://cti.example:bad/', 'https://cti.example/\n'):
            with self.assertRaises(ValueError): legacy_dashboard_url(invalid)

    def test_retained_legacy_compile_runtime_and_compare_failures_remain_readable(self):
        legacy = Store.create(self.root / 'legacy')
        import_phase0(legacy)
        original = legacy.records()
        catalog = Catalog(legacy)
        tags = {item.get('raw_tag') for item in catalog.items['attempt'].values()}
        self.assertTrue({'CompileErr', 'ExecErr', 'DiffPgmOut'} <= tags)
        self.assertTrue(catalog.ordered['run'])
        self.assertEqual(legacy.records(), original)

    def test_projection_recovery_does_not_change_journal_or_evidence(self):
        head = (self.store.root / 'head.json').read_bytes()
        journal = {path.name: path.read_bytes() for path in (self.store.root / 'journal').iterdir()}
        database = self.store.database
        self.assertTrue(database.exists())
        database.unlink()
        self.store.recover()
        self.assertEqual((self.store.root / 'head.json').read_bytes(), head)
        self.assertEqual({path.name: path.read_bytes() for path in (self.store.root / 'journal').iterdir()}, journal)
        self.assertEqual(self.store.records(), self.original)


if __name__ == '__main__':
    unittest.main()
