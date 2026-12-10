"""Python client and fixed worker for the isolated Java dTM pilot."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tarfile
import tempfile

from . import phase_worker
from .adapters.native_recipe import build_recipe
from .harness_result import verify_return
from .ingest import Batch
from .records import canonical
from .snapshots import Entry, read_regular
from .store import Store, atomic_write, sha256

UNIT = 'Regression/NativePilot'
CAMPAIGN = 'dtm-native-pilot'
USER = 'opencti-pilot'
VARIANTS = ('pass', 'mismatch', 'cancel', 'peer')
TICKET = re.compile(r'[0-9a-f]{32}')
TASK = re.compile(r'([0-9]{1,9}):1:Regression/NativePilot')
BASELINE = b'expected output\n'
ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}
SOURCE = b'''#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "cancel") == 0) {
        puts("ready for cancellation");
        fflush(stdout);
        sleep(20);
    }
    puts(argc == 2 && strcmp(argv[1], "mismatch") == 0
        ? "observed output" : "expected output");
    return 0;
}
'''


def case_name(variant):
    return 'peer.c' if variant == 'peer' else 'probe.c'


def fixture(variant):
    if variant not in VARIANTS:
        raise ValueError('Unknown native pilot variant')
    name = case_name(variant)
    stem = Path(name).stem
    source = f'groups/{UNIT}/Src/{name}'
    master = f'groups/{UNIT}/Masters/{stem}.out'
    code = SOURCE.replace(b'"cancel"', b'"peer"').replace(b'sleep(20)', b'sleep(8)') if variant == 'peer' else SOURCE
    expected = b'ready for cancellation\n' + BASELINE if variant == 'peer' else BASELINE
    inputs = {source: code, master: expected}
    options = {
        **ENV, 'CC': '/usr/bin/cc', 'MASTER_FILE_PATH': '../Masters',
        'RUN_OPTIONS': variant, 'RUN_TESTS_CHECK_EXIT': 'true', 'RUN_TESTS_PAD_OUTPUT': 'false',
    }
    spec = build_recipe({
        'unit': UNIT, 'id': f'{UNIT}/{name}', 'name': name,
        'sources': [{'path': source, 'frontend': 'CC'}], 'auxiliary': [],
        'options': {name: {'value': value} for name, value in options.items()},
    }, {name: Entry(0o444, data) for name, data in inputs.items()}, native_only=True)
    # This fixture has no external dependency or initial-work mounts.
    spec['environment'] = {**ENV, 'CC': '/usr/bin/cc'}
    return inputs, spec


def ticket_id(value):
    if not isinstance(value, str) or not TICKET.fullmatch(value):
        raise ValueError('Expected a ticket of 32 lowercase hexadecimal digits')
    return value


def private_directory(path):
    if path.resolve(strict=True) != path or not path.is_dir():
        raise ValueError('Expected a canonical, nonsymlink pilot directory')
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('The pilot directory must be private to the scheduler account')


def workspace(root, ticket):
    private_directory(root)
    if not re.fullmatch(r'/[a-zA-Z0-9_./-]+', str(root)):
        raise ValueError('Unsupported character in the pilot spool path')
    return root / ('job-' + ticket_id(ticket))


def save(path, value):
    atomic_write(path, canonical(value), mode=0o400)


def load(path):
    return json.loads(path.read_bytes())


@contextmanager
def lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'rb') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextmanager
def scheduler(port):
    with socket.create_connection(('127.0.0.1', port), timeout=5) as sock:
        with sock.makefile('rwb') as stream:
            yield stream


def send(stream, *fields):
    stream.write(('%'.join(map(str, fields)) + '\n').encode('ascii'))
    stream.flush()


def receive(stream, prefix):
    for _ in range(64):
        raw = stream.readline(16384)
        if not raw or not raw.endswith(b'\n'):
            raise OSError('Scheduler closed the connection before ' + prefix)
        line = raw.decode('ascii').rstrip('\r\n')
        tag, _, value = line.partition('%')
        if tag == prefix:
            return value
        if tag == 'FAIL':
            raise ValueError(value)
        if tag not in {'MSG', 'FINISH', 'TASKOUT'}:
            raise ValueError('Unexpected scheduler response: ' + tag)
    raise OSError('Scheduler did not acknowledge ' + prefix)


def status(work):
    private_directory(work)
    receipt = json.loads(read_regular(work / 'request.json', limit=4096))
    task = receipt.get('task') if isinstance(receipt, dict) else None
    match = TASK.fullmatch(task) if isinstance(task, str) else None
    if (match is None or receipt.get('schema') != 'opencti.dtm-pilot-request/v1'
            or receipt.get('group') != match[1] or receipt.get('variant') not in VARIANTS
            or work.name != 'job-' + ticket_id(receipt.get('ticket', ''))
            or receipt.get('state') not in ('submission_uncertain', 'queued')):
        raise ValueError('The pilot request has an invalid identity')
    output = work / 'output'
    if output.exists():
        private_directory(output)
    if (output / 'result.json').is_file():
        report = json.loads(read_regular(output / 'result.json', limit=1024 * 1024))
        if (not isinstance(report, dict) or report.get('schema') != 'opencti.phase-observation/v1'
                or report.get('verdict') not in ('passed', 'failed', 'cancelled', 'incomplete')
                or not isinstance(report.get('tag'), str)):
            raise ValueError('The pilot result has an invalid observation')
        return {**receipt, 'state': report['verdict'], 'tag': report['tag']}
    if (work / 'cancel.json').is_file():
        cancel_state = json.loads(read_regular(work / 'cancel.json', limit=4096))
        if cancel_state not in ('pending', 'running'):
            raise ValueError('The pilot cancellation has an invalid observation')
        if cancel_state == 'pending' and (work / 'TMmsgs/dtm_cancel.1').is_file():
            return {**receipt, 'state': 'cancelled', 'tag': 'CancelledBeforeLaunch'}
        return {**receipt, 'state': 'cancel_requested'}
    if (work / 'output/started').is_dir():
        return {**receipt, 'state': 'running'}
    return receipt


def submit(root, port, ticket, variant):
    work = workspace(root, ticket)
    with lock(root / (work.name + '.lock')):
        work.mkdir(mode=0o700, exist_ok=True)
        private_directory(work)
        request = work / 'request.json'
        if request.exists():
            if load(request)['variant'] != variant:
                raise ValueError('Ticket already belongs to a different variant')
            return status(work)
        # No task can launch before CLSGRP. Persist the identity before crossing
        # that boundary, so a lost acknowledgement cannot cause a duplicate.
        (work / 'TMmsgs').mkdir(exist_ok=True)
        receipt = {'schema': 'opencti.dtm-pilot-request/v1', 'ticket': ticket,
                   'variant': variant, 'state': 'submitting'}
        with scheduler(port) as stream:
            send(stream, 'OPENGRP', USER, 2, 'Default', 'Linux', platform.machine(), 'null',
                 0, work / 'scheduler.log', 'native', 'None', work, work.name, 1)
            receive(stream, 'GRPOPEN')
            send(stream, 'RUN', UNIT)
            task = receive(stream, 'ACCEPT')
            match = TASK.fullmatch(task)
            if match is None:
                raise ValueError('Unexpected scheduler task identity')
            receipt.update(state='submission_uncertain', task=task, group=match[1])
            save(request, receipt)
            send(stream, 'CLSGRP')
            if receive(stream, 'GRPQUEUED') != receipt['group']:
                raise ValueError('Unexpected scheduler group acknowledgement')
            receipt['state'] = 'queued'
            save(request, receipt)
        return status(work)


def cancel(work, port):
    with lock(work.parent / (work.name + '.lock')):
        return _cancel_locked(work, port)


def _cancel_locked(work, port):
    before = status(work)
    if before['state'] not in {'queued', 'running', 'submission_uncertain'}:
        return before
    with scheduler(port) as stream:
        send(stream, 'KILL', USER, before['group'], 1, work)
        try:
            reply = receive(stream, 'KILLED')
        except OSError:
            after = status(work)
            if after['state'] in {'passed', 'failed', 'cancelled', 'incomplete'}:
                return after
            raise
        group, task, state = reply.split('%')
        if (group, task) != (before['group'], '1') or state not in {'pending', 'running'}:
            raise ValueError('Unexpected cancellation acknowledgement')
        save(work / 'cancel.json', state)
    return status(work)


def toolchain():
    return {
        'os': platform.system(), 'arch': platform.machine(),
        'cc_sha256': sha256(Path('/usr/bin/cc').read_bytes()),
        'diff_sha256': sha256(Path('/usr/bin/diff').read_bytes()),
        'cc_version': subprocess.check_output(['/usr/bin/cc', '--version'], env=ENV, text=True).splitlines()[0],
    }


def worker(root, work, task):
    if platform.system() != 'Linux' or work != workspace(root, work.name.removeprefix('job-')):
        raise ValueError('The worker requires the registered Linux pilot workspace')
    private_directory(work)
    with lock(work / 'worker.lock'):
        receipt = load(work / 'request.json')
        if TASK.fullmatch(task) is None or receipt['task'] != task or work.name != 'job-' + receipt['ticket']:
            raise ValueError('Task does not match its durable request')
        output = work / 'output'
        print(f'PID {os.getpid()}', flush=True)
        if output.exists():
            # Java transport retries may acknowledge a completed result but
            # must never rerun a task whose output directory already exists.
            verified_result(work)
        else:
            output.mkdir(mode=0o700)
            inputs, spec = fixture(receipt['variant'])
            packet = work / 'packet'
            packet.mkdir(mode=0o700)
            for name, data in inputs.items():
                path = packet / name
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, data, mode=0o400)
            atomic_write(packet / 'recipe.json', canonical(spec), mode=0o400)
            save(output / 'toolchain.json', toolchain())
            phase_worker.IN = phase_worker.INPUT = packet
            phase_worker.OUT = output
            phase_worker.WORK = work / 'capture/work'
            phase_worker.main(cancellation=(work / 'TMmsgs/dtm_cancel.1').is_file, base_environment={})
            verified_result(work)
        print('%%RTN%% 0', flush=True)


def verified_result(work):
    output = work / 'output'
    observation = (output / 'result.json').read_bytes()
    recipe = (work / 'packet/recipe.json').read_bytes()
    archive = (output / 'evidence.tar').read_bytes()
    report, files = verify_return(json.loads(recipe), sha256(recipe), observation, archive,
                                  cooperative_cancellation=True)
    if report['schema'] != 'opencti.phase-observation/v1':
        raise ValueError('Unknown worker observation format')
    return report, recipe, archive, observation, files


def attempt_key(ticket, variant='mismatch'):
    return [CAMPAIGN, ticket_id(ticket), f'{UNIT}/{case_name(variant)}', '1']


def collect(work, store):
    state = status(work)
    if not (work / 'output/result.json').is_file():
        raise ValueError(f"No worker evidence is available for the {state['state']} attempt")
    report, recipe, archive, observation, files = verified_result(work)
    inputs, spec = fixture(state['variant'])
    if canonical(spec) != recipe:
        raise ValueError('Worker recipe does not match the registered pilot case')
    key = attempt_key(state['ticket'], state['variant'])
    test = key[2]
    source, filename = spec['files'][0]
    master_name = spec['stem'] + '.out.master'
    if files.get(filename) != inputs[source] or files.get(master_name) != inputs[spec['baseline'][master_name]]:
        raise ValueError('Worker evidence is missing the registered source or master')
    batch = Batch()
    master = batch.data(files[master_name])
    label = 'dTM native regression pilot'
    verdict = report['verdict']
    batch.add('campaign', key[:1], {'label': label})
    batch.add('test', [CAMPAIGN, test], {'label': test})
    batch.add('run', key[:2], {'label': f"dTM {state['variant']} {state['ticket'][:8]}",
                               'state': 'completed' if verdict in {'passed', 'failed'} else verdict,
                               'totals': [1, int(verdict == 'passed'), int(verdict == 'failed')] if verdict in {'passed', 'failed'} else None})
    batch.add('baseline', [master], {'label': 'dTM pilot source master', 'sha256': master}, [master])
    batch.add('attempt', key, {'label': test, 'status': verdict, 'raw_tag': report['tag'],
                               'baseline_id': master, 'preservation': 'inspection_only', 'harness': 'regression',
                               'provenance': {'provider': 'dtm-native-pilot', 'task': state['task'],
                                              'variant': state['variant']}})
    for phase in report['phases']:
        batch.add('phase', key + [phase['phase']], phase)
    files.update({'capture.tar': archive, 'recipe.json': recipe, 'observation.json': observation,
                  'toolchain.json': (work / 'output/toolchain.json').read_bytes()})
    batch.artifact(key, files)
    return {'sequence': store.commit(f"dtm-native-pilot:{state['ticket']}", batch.records, batch.objects),
            'attempt': key, 'status': verdict, 'tag': report['tag']}


def replay(store, ticket, output):
    key = attempt_key(ticket)
    manifest = next((row['data'] for row in store.records()
                     if row['kind'] == 'manifest' and row['key'] == key), None)
    if not manifest or manifest['state'] != 'verified':
        raise ValueError('Collect the verified pilot attempt before replay')
    digests = {entry['path']: entry['sha256'] for entry in manifest['entries']}

    def read(name):
        return store.read_object(digests[name])

    report = json.loads(read('observation.json'))
    if report['tag'] != 'DiffPgmOut' or report['verdict'] != 'failed':
        raise ValueError('This pilot replays the output mismatch variant')
    _, spec = fixture('mismatch')
    if (canonical(spec) != read('recipe.json') or read('probe.c') != SOURCE
            or read('probe.out.master') != BASELINE or toolchain() != json.loads(read('toolchain.json'))):
        raise ValueError('Replay requires the registered input and matching Linux compiler/comparator')
    scripts = []
    with tempfile.TemporaryDirectory() as scratch:
        for phase in spec['phases']:
            phase_worker.recipe(Path(scratch), 'probe', phase)
            name = f"probe.{phase.get('suffix', phase['name'])}.sh"
            if (Path(scratch) / name).read_bytes() != read(name):
                raise ValueError('Captured phase script differs from the approved recipe')
            scripts.append((phase['name'], name))
    # Execute only recipes verified above. The saved environment is preserved
    # for inspection and must match the deterministic recipe before reuse.
    saved = read('probe.env')
    expected = b'export CC=/usr/bin/cc\nexport LC_ALL=C\nexport PATH=/usr/bin:/bin\n'
    if saved != expected:
        raise ValueError('Captured environment differs from the approved recipe')
    output.mkdir(mode=0o700)
    atomic_write(output / 'probe.c', read('probe.c'), mode=0o600)
    atomic_write(output / 'probe.out.master', read('probe.out.master'), mode=0o400)
    atomic_write(output / 'probe.env', saved, mode=0o400)
    for _, name in scripts:
        atomic_write(output / name, read(name), mode=0o500)
    codes = {}
    for phase, name in scripts:
        result = subprocess.run(['/bin/bash', name], cwd=output, env=spec['environment'],
                                capture_output=True, timeout=30)
        codes[phase] = result.returncode
        if result.returncode:
            break
    tag = 'DiffPgmOut' if codes.get('compare') == 1 else 'ReplayChanged'
    return {'state': 'reproduced' if tag == report['tag'] else 'changed', 'tag': tag, 'phases': codes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, help='canonical private spool shared with Java dTM')
    parser.add_argument('--port', type=int, help='loopback Java dTM port')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('submit', 'status', 'cancel', 'collect', 'replay'):
        command = commands.add_parser(name)
        command.add_argument('ticket')
        if name == 'submit':
            command.add_argument('variant', choices=VARIANTS)
        if name in {'collect', 'replay'}:
            command.add_argument('--store', type=Path, required=True)
        if name == 'replay':
            command.add_argument('--output', type=Path, required=True)
    launcher = commands.add_parser('worker', help=argparse.SUPPRESS)
    launcher.add_argument('spool', type=Path)
    launcher.add_argument('work', type=Path)
    launcher.add_argument('task')
    args = parser.parse_args()
    try:
        if args.command == 'worker':
            worker(args.spool, args.work, args.task)
            return 0
        if args.command == 'replay':
            result = replay(Store(args.store), args.ticket, args.output)
        else:
            if args.root is None:
                parser.error('--root is required for ' + args.command)
            if args.command in {'submit', 'cancel'} and not (args.port and 0 < args.port <= 65535):
                parser.error('--port is required for ' + args.command)
            work = workspace(args.root, args.ticket)
            if args.command == 'submit':
                result = submit(args.root, args.port, args.ticket, args.variant)
            elif args.command == 'cancel':
                result = cancel(work, args.port)
            elif args.command == 'collect':
                store = Store(args.store) if args.store.exists() else Store.create(args.store)
                result = collect(work, store)
            else:
                result = status(work)
        print(json.dumps(result, sort_keys=True))
        return int(args.command == 'replay' and result['state'] != 'reproduced')
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(f'dTM pilot: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
