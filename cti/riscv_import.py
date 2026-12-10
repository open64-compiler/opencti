"""Snapshot retained GCC-screen data into an inspection-only native store.

Reads source files without running tools or modifying evidence. Import identity
includes every captured byte; repeated imports reuse the same immutable run.
This importer does not certify compiler correctness or construct replay closure.
"""
import argparse
from collections import Counter, defaultdict
import csv
from io import StringIO
import json
from pathlib import Path, PurePosixPath

from .ingest import Batch, BINARY_LIMIT
from .records import canonical, identity
from .store import Store, sha256

MAX_TOTAL = 256 * 1024 * 1024


def profile_fields(case):
    return [case.get(field) for field in ("coverage", "march", "abi", "optimization")]


def relative(value):
    path = PurePosixPath(value)
    if not value or path.is_absolute() or path.as_posix() != value or any(x in ('', '.', '..') for x in value.split('/')) or '\\' in value:
        raise ValueError('Expected a normalized relative evidence path')
    return path


def import_run(source, destination, *, suite=None):
    """Validate a stable source snapshot before any commit; never execute it."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    suite = Path(suite).resolve(strict=True) if suite else None
    protected = [source] + ([suite] if suite else [])
    review_root = source.parent.parent
    if (review_root / 'receipt.json').is_file(): protected.append(review_root)
    if any(folder == destination.resolve() or folder in destination.resolve().parents for folder in protected):
        raise ValueError('Store must be outside original evidence and source directories')
    if destination.exists() and not (destination / 'head.json').is_file():
        raise ValueError('Existing destination is not an OpenCTI store')
    snapshots, inventory, case_files = {}, {}, {}
    total = 0

    def read(path, logical):
        nonlocal total
        if path.is_symlink() or not path.is_file():
            raise ValueError('Evidence must be a regular file: ' + logical)
        before = path.stat()
        if before.st_size > BINARY_LIMIT:
            raise ValueError('Object exceeds the retained-object limit: ' + logical)
        data = path.read_bytes()
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError('Evidence changed during read: ' + logical)
        total += len(data)
        if total > MAX_TOTAL:
            raise ValueError('Import exceeds total snapshot limit')
        snapshots[path] = sha256(data)
        inventory[logical] = sha256(data)
        return data

    table = read(source / 'results.csv', 'results.csv')
    rows = list(csv.DictReader(StringIO(table.decode('utf-8'))))
    required = {'id', 'opencti', 'opencti_status', 'evidence', 'source', 'outcome', 'coverage', 'march', 'abi', 'optimization'}
    if not rows or len(rows) > 20000 or not required <= rows[0].keys():
        raise ValueError('Missing or invalid GCC screen CSV columns')
    if len({r['id'] for r in rows}) != len(rows) or len({r['opencti'] for r in rows}) != len(rows):
        raise ValueError('Duplicate case identity')
    metadata = {'results.csv': table}
    for name in ('results.txt', 'enrolled.txt', 'excluded.json'):
        if (source / name).exists():
            metadata[name] = read(source / name, name)
    review = source.parent.parent
    receipt = {}
    for name in ('receipt.json', 'results.json'):
        if (review / name).is_file():
            data = read(review / name, 'review/' + name)
            metadata['review/' + name] = data
            if name == 'receipt.json': receipt = json.loads(data)
    cases = []
    groups = defaultdict(list)
    for row in rows:
        relative(row['id']); relative(row['opencti'])
        folder = source.joinpath(*relative(row['evidence']).parts)
        if folder.is_symlink() or source not in folder.resolve(strict=True).parents:
            raise ValueError('Evidence escapes the source run')
        files = dict(metadata)
        case_files[folder] = sorted(folder.rglob('*'))
        for path in case_files[folder]:
            if path.is_symlink(): raise ValueError('Symlink dependency requires explicit capture: ' + str(path))
            if path.is_file():
                name = 'case/' + path.relative_to(folder).as_posix()
                files[name] = read(path, row['id'] + '/' + name)
        if 'case/result.json' not in files:
            raise ValueError('Missing case result.json: ' + row['id'])
        result = json.loads(files['case/result.json'])
        for field in ('source', 'outcome', 'coverage', 'march', 'abi', 'optimization', 'native_object'):
            if field in result and field in row and str(result[field] or '') != row[field]:
                raise ValueError('CSV and case receipt disagree: ' + row['id'] + '/' + field)
        if row['outcome'] != 'pass' and row['opencti_status'] != 'ScriptTestFailure':
            raise ValueError('Unsupported or incomplete CTI verdict: ' + row['id'])
        passed = row['outcome'] == 'pass'
        if passed != row['opencti_status'].startswith('Success'):
            raise ValueError('CTI verdict and screen outcome disagree: ' + row['id'])
        if suite:
            original = suite.joinpath(*relative(row['source']).parts)
            if suite not in original.resolve(strict=True).parents:
                raise ValueError('Source file escapes the declared suite')
            files['source/' + row['source']] = read(original, row['id'] + '/source')
        scope = tuple(row[x] for x in ('coverage', 'march', 'abi', 'optimization'))
        cases.append((row, files, scope))
        groups[scope].append(row)
    # Detect modification after capture before creating/publishing the destination.
    for folder, files in case_files.items():
        if sorted(folder.rglob('*')) != files:
            raise ValueError('Evidence directory changed during import')
    for path, digest in snapshots.items():
        if path.is_symlink() or sha256(path.read_bytes()) != digest:
            raise ValueError('Source changed before publication: ' + str(path))
    digest = sha256(canonical(inventory))
    run_key = digest
    batch = Batch()
    provenance = {'source': str(source), 'sha256': digest}
    excluded = json.loads(metadata.get('excluded.json', b'[]'))
    for scope, members in sorted(groups.items()):
        campaign = 'riscv-gcc:' + sha256(canonical(scope))[:20]
        label = 'RISC-V GCC · ' + ' / '.join(scope)
        batch.add('campaign', [campaign], {'label': label, 'group': 'riscv-gcc'})
        passed = sum(r['outcome'] == 'pass' for r in members)
        batch.add('run', [campaign, run_key], {'label': source.name + ' · ' + str(receipt.get('producer_commit', 'unrecorded'))[:12],
            'state': 'completed', 'totals': [len(members), passed, len(members)-passed],
            'started_at': receipt.get('end_utc'), 'compiler': 'Open64 ' + str(receipt.get('producer_commit', 'revision unrecorded')),
            'options': dict(zip(('Coverage', 'ISA', 'ABI', 'Optimization'), scope)),
            'log_digest': batch.data(table), 'provenance': provenance}, [sha256(table)])
    for row, files, scope in cases:
        campaign = 'riscv-gcc:' + sha256(canonical(scope))[:20]
        key = [campaign, run_key, row['opencti'], 'original']
        batch.add('test', [campaign, row['opencti']], {'label': row['source']})
        batch.add('attempt', key, {'label': row['source'], 'status': 'passed' if row['outcome']=='pass' else 'failed',
            'category': 'passed' if row['outcome']=='pass' else 'new', 'raw_tag': row['opencti_status'],
            'test_scope': ' / '.join(scope) + ' · outcome=' + row['outcome'] + ' · native_object=' + row.get('native_object',''),
            'preservation': 'inspection_only', 'provenance': provenance})
        files['import/case.csv.json'] = canonical(row)
        batch.artifact(key, files, requirements=[{'name': 'Inspection snapshot only: compiler/runtime, baseline and independent replay closure are not qualified'}])
        for path in files:
            if path.startswith('case/') and path.endswith('.log'):
                batch.add('phase', key + [path[5:-4]], {'phase': path[5:-4], 'outcome': 'recorded_log'})
    summary = {'schema':'opencti.riscv-import/v1', 'snapshot_sha256':digest, 'enrolled':len(rows),
               'outcomes':dict(Counter(r['outcome'] for r in rows)), 'excluded_count':len(excluded),
               'campaigns':len(groups), 'inspection_only':True, 'runtime_verified':False}
    batch.add('annotation', ['riscv-import:' + digest], summary)
    store = Store(destination) if destination.exists() else Store.create(destination)
    store.commit('riscv-import:' + digest, batch.records, batch.objects)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--suite', type=Path, help='Optional imported GCC testsuite root for source snapshots')
    args = parser.parse_args()
    try:
        print(json.dumps(import_run(args.source, args.state_dir, suite=args.suite), indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, 'Import failed: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
