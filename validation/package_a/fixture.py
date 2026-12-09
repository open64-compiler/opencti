"""Create disposable data for package A dashboard checks, never test execution."""
import argparse
import json
from pathlib import Path

from cti.ingest import Batch, row
from cti.known_failures import PREFIX
from cti.records import identity
from cti.store import Store

FIXTURE = Path(__file__).with_name('continuity.json')
CAMPAIGN = 'package-a-continuity'
GROUP = 'Regression/Continuity'


def populate(store):
    spec = json.loads(FIXTURE.read_text())
    batch = Batch()
    baseline = batch.data(b'expected original baseline\n')
    long_log = b'BEGIN original\n' + b'stable diagnostic line\n' * 4000 + b'FINAL marker <script>window.fixtureLeak=true</script>\n'
    batch.add('campaign', [CAMPAIGN], {'label': 'Package A fixtures', 'group': 'continuity'})
    batch.add('baseline', ['continuity-original'], {'label': 'Pinned original master', 'sha256': baseline}, [baseline])
    completed = spec['completed']
    run = [CAMPAIGN, completed['run']]
    log_digest = batch.data(b'Package A synthetic display fixture; not a compiler run.\n')
    batch.add('run', run, {'label': 'Compile / runtime / compare failures', 'state': 'completed',
                          'started_at': '2026-12-08T12:00:00', 'totals': completed['totals'], 'order': 99,
                          'test_groups': completed['groups'], 'compiler': 'Fixture compiler - not executed',
                          'options': {'OPT_LEVEL': '2'}, 'log_digest': log_digest}, [log_digest])
    cases = {}
    for test in completed['tests']:
        name = GROUP + '/' + test['group'] + '/' + test['name']
        key = run + [name, 'original']
        batch.add('test', [CAMPAIGN, name], {'label': name})
        batch.add('attempt', key, {'label': name, **{k: test[k] for k in ('status', 'category', 'raw_tag')},
                                  'baseline_id': 'continuity-original', 'preservation': 'unavailable',
                                  'expected_rejection': test.get('expected_rejection', False)})
        batch.add('phase', key + [test['phase']], {'phase': test['phase'], 'recipe': 'scripts/' + test['phase'] + '.sh',
                                                   'outcome': 'expected_rejection' if test.get('expected_rejection') else 'failed'})
        batch.artifact(key, {'source/case.c': b'/* Synthetic source display fixture. */\n',
                            'scripts/compile.sh': b'# Recorded compile recipe fixture; not executable.\n',
                            'scripts/run.sh': b'# Recorded run recipe fixture; not executable.\n',
                            'scripts/compare.sh': b'# Recorded compare recipe fixture; not executable.\n',
                            'logs/phase.log': long_log if test['name'] == 'compare.c' else (test['raw_tag'] + '\n').encode(),
                            'empty.log': b'', 'binary.bin': b'\x00ELF fixture\x00',
                            'Masters/alternate.out': b'alternate retained master\n'},
                       requirements=[{'name': 'Qualified worker/runtime not enabled in this fixture'}])
        attempt = identity('attempt', key)
        cases[test['name']] = attempt
        if test['name'] == 'known.c':
            batch.add('annotation', [PREFIX + attempt], {'known': True, 'action': 'mark', 'author': 'Fixture reviewer',
                      'comment': 'Initial known failure note', 'recorded_at': '2026-12-08T12:01:00Z'})
    for index, item in enumerate(spec['nonfinal'] + spec['reconciliation']):
        slug = item.get('key') or item['state']
        name = GROUP + '/' + slug
        key = [CAMPAIGN, slug]
        batch.add('run', key, {'label': slug, 'state': item['state'], 'totals': item.get('totals', [1, 1, 0]),
                              'normalization': item.get('normalization'), 'started_at': '2026-12-08T11:00:00',
                              'test_groups': [name], 'order': index})
        batch.add('test', [CAMPAIGN, name], {'label': name})
        attempt = key + [name, 'original']
        batch.add('attempt', attempt, {'label': name, 'status': 'cancelled' if slug == 'cancelled' else 'missing',
                                     'category': 'incomplete_unit', 'preservation': 'unavailable'})
        batch.artifact(attempt, {'logs/available.log': b'Last available worker observation.\n'}, missing=['logs/final.log'])
    store.commit('package-a-fixture', batch.records, batch.objects)
    known = cases['known.c']
    store.commit('fixture-note-history', [{'kind': 'annotation', 'key': [PREFIX + known], 'version': 2,
                 'data': {'known': True, 'action': 'mark', 'author': 'Fixture reviewer',
                          'comment': 'Known fixture note', 'recorded_at': '2026-12-08T12:02:00Z'}}])
    return {'campaign': identity('campaign', [CAMPAIGN]), 'run': identity('run', run), 'attempts': cases,
            'baseline': baseline, 'log': batch.data(long_log)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(populate(Store.create(args.state_dir)), indent=2))


if __name__ == '__main__':
    main()
