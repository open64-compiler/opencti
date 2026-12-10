"""Exercise the Python CLI and real Java scheduler inside a disposable Linux container."""

import hashlib
import json
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[2]
MISMATCH, ACTIVE, PENDING, PASS, PEER = (digit * 32 for digit in '12345')


def port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def configuration(directory, spool, server_port, aux_port, slots=1):
    template = (REPO / 'dtm/conf/dTM_conf.xml').read_text()
    config = directory / 'pilot.xml'
    config.write_text(template.split('\n<dTM>', 1)[0] + f'''
<dTM>
  <server>
    <dtmhome>{REPO}/dtm</dtmhome>
    <host>127.0.0.1</host>
    <port>{server_port}</port>
    <auxport>{aux_port}</auxport>
    <rsh>/bin/false</rsh>
    <loadmonitor>/bin/false</loadmonitor>
    <loadmonport>{port()}</loadmonport>
    <loadmontimeout>10</loadmontimeout>
    <sysinfo>/bin/false</sysinfo>
    <admin>opencti-pilot</admin>
    <webaccount>opencti-pilot</webaccount>
    <defworkdir>{spool}</defworkdir>
    <defservice>native</defservice>
    <log>{directory}/scheduler.log</log>
    <errorlog>{directory}/scheduler.err</errorlog>
    <launchgroupcount>1</launchgroupcount>
    <launchgroupwait>10</launchgroupwait>
  </server>
  <machine>
    <host>127.0.0.1</host><os>Linux</os><arch>{platform.machine()}</arch>
    <cpus>{slots}</cpus><service>native</service>
  </machine>
  <pool><name>Default</name><host>127.0.0.1</host></pool>
  <user><name>opencti-pilot</name><mpool>Default</mpool><priority>2</priority></user>
</dTM>
''')
    return config


def wait_until(description, check, *, limit=15):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError(f'Timed out waiting for {description}')


def exchange(port_number, line):
    with socket.create_connection(('127.0.0.1', port_number), timeout=1) as conn:
        conn.sendall((line + '\n').encode('ascii'))
        with conn.makefile() as stream:
            return stream.readline().strip()


def fingerprint(directory):
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.rglob('*') if p.is_file()}


def exercise(directory, spool, server_port, stop_scheduler, slots):
    store = directory / 'store'
    commands = [sys.executable, '-B', '-m', 'cti.dtm_pilot', '--root', str(spool),
                '--port', str(server_port)]

    def cli(*args):
        proc = subprocess.run([*commands, *map(str, args)], cwd=REPO, capture_output=True,
                              text=True, timeout=35)
        if proc.returncode:
            raise AssertionError(f'{args[0]} failed: {proc.stderr}')
        return json.loads(proc.stdout)

    def state(ticket, *states):
        def current():
            result = cli('status', ticket)
            return result if result['state'] in states else None
        return wait_until(f'{ticket[0]} state {states}', current)

    assert exchange(server_port, 'DUMPPOOLSTATE%Default').startswith('CURPOOLSTATE')
    assert exchange(server_port, 'ADDPOOL%other').startswith('FAIL%')
    assert exchange(server_port, 'OPENGRP%client-supplied-command').startswith('FAIL%')

    submitted = cli('submit', MISMATCH, 'mismatch')
    repeated = cli('submit', MISMATCH, 'mismatch')
    assert submitted['task'] == repeated['task']
    mismatch = state(MISMATCH, 'failed')
    if mismatch['tag'] != 'DiffPgmOut':
        failure_output = spool / ('job-' + MISMATCH) / 'output'
        details = {path.name: path.read_text(errors='replace') for path in failure_output.glob('*.stderr')}
        raise AssertionError((mismatch, details))
    original = spool / ('job-' + MISMATCH)
    original_capture = fingerprint(original / 'capture')
    assert original_capture
    collected = cli('collect', MISMATCH, '--store', store)
    assert cli('collect', MISMATCH, '--store', store) == collected
    assert fingerprint(original / 'capture') == original_capture

    active = cli('submit', ACTIVE, 'cancel')
    active_output = spool / ('job-' + ACTIVE) / 'output'
    runtime = active_output / 'run.0.stdout'
    wait_until('native process readiness', lambda:
               runtime.is_file() and b'ready for cancellation\n' in runtime.read_bytes())
    assert cli('status', ACTIVE)['state'] == 'running'

    if slots == 2:
        peer = cli('submit', PEER, 'peer')
        peer_output = spool / ('job-' + PEER) / 'output' / 'run.0.stdout'
        wait_until('second slot active', lambda: peer_output.is_file()
                   and b'ready for cancellation' in peer_output.read_bytes())
        assert peer['task'] != active['task']
        assert cli('status', ACTIVE)['state'] == cli('status', PEER)['state'] == 'running'
        # Each call uses a new process. Tear down the original submitter and
        # rediscover the running task from its durable ticket on a fresh client.
        assert cli('submit', PEER, 'peer')['task'] == peer['task']

    pending = cli('submit', PENDING, 'pass')
    assert pending['state'] == 'queued'
    assert cli('cancel', PENDING)['tag'] == 'CancelledBeforeLaunch'
    assert cli('cancel', PENDING)['state'] == 'cancelled'
    assert not (spool / ('job-' + PENDING) / 'output').exists()

    # A valid group ID with a different job directory must not cancel a task.
    wrong = spool / ('job-' + PENDING)
    assert exchange(server_port, f"KILL%opencti-pilot%{active['group']}%1%{wrong}").startswith('FAIL%')
    assert cli('status', ACTIVE)['state'] == 'running'

    assert cli('submit', PASS, 'pass')['state'] == 'queued'
    cancelled = cli('cancel', ACTIVE)
    assert cancelled['state'] in {'cancel_requested', 'cancelled'}
    assert state(ACTIVE, 'cancelled')['tag'] == 'Cancelled'
    report = json.loads((active_output / 'result.json').read_bytes())
    run = report['phases'][-1]
    assert run['phase'] == 'run' and run['steps'][-1]['cancelled']
    assert run['steps'][-1]['signal'] in {9, 15}
    cli('collect', ACTIVE, '--store', store)
    if slots == 2:
        assert state(PEER, 'passed')['tag'] == 'SuccessExec'
        peer_capture = cli('collect', PEER, '--store', store)
        assert peer_capture['attempt'][2].endswith('/peer.c')
        assert cli('collect', PEER, '--store', store) == peer_capture
    assert state(PASS, 'passed')['tag'] == 'SuccessExec'
    cli('collect', PASS, '--store', store)
    assert not (spool / ('job-' + PENDING) / 'output').exists()

    # Remove every original execution directory before replaying twice from
    # committed objects. Both reconstructions must keep the original master.
    stop_scheduler()
    shutil.rmtree(spool)
    objects = store / 'objects'
    before = fingerprint(objects)
    assert before
    for name in ('replay-a', 'replay-b'):
        output = directory / name
        replayed = cli('replay', MISMATCH, '--store', store, '--output', output)
        assert replayed == {'state': 'reproduced', 'tag': 'DiffPgmOut',
                            'phases': {'compile': 0, 'link': 0, 'run': 0, 'compare': 1}}
        assert (output / 'probe.out').read_bytes() == b'observed output\n'
        assert (output / 'probe.out.master').read_bytes() == b'expected output\n'
        assert (output / 'probe.out.diff').stat().st_size > 0
        assert (output / 'probe.compile.sh').stat().st_mode & 0o100
        if name == 'replay-a':
            # A local debugging edit must be invisible to replay B.
            (output / 'probe.c').write_text('int main(void) { return 99; }\n')
    assert (directory / 'replay-b/probe.c').read_bytes() != (directory / 'replay-a/probe.c').read_bytes()
    assert fingerprint(objects) == before
    return {
        'architecture': platform.machine(), 'perl_available': False,
        'scheduler': 'Java dTM, loopback', 'slots': slots,
        **({'distinct_cases_concurrent': True, 'cancelled_attempt_only': True,
            'fresh_client_same_task': True, 'peer_evidence_collected': True} if slots == 2 else {}),
        'restricted_requests': True, 'repeat_submission_same_task': True,
        'failure': mismatch['tag'], 'duplicate_collection_same_transaction': True,
        'pending_cancellation': 'cancelled before launch',
        'running_cancellation': {'phase': 'run', 'signal': run['steps'][-1]['signal']},
        'slot_released': True, 'followup': 'SuccessExec',
        'independent_replays': 2, 'spool_removed': True, 'scheduler_stopped_before_replay': True,
        'debug_edit_isolated': True, 'original_capture_unchanged': True, 'store_objects_unchanged': True,
    }


def main():
    slots = 2 if sys.argv[1:] == ['--two-slots'] else 1
    if platform.system() != 'Linux' or shutil.which('perl') is not None:
        raise SystemExit('Run in the isolated Linux image without a Perl interpreter')
    with tempfile.TemporaryDirectory(prefix='opencti-dtm-') as scratch:
        directory = Path(scratch)
        spool = directory / 'spool'
        spool.mkdir(mode=0o700)
        classes = directory / 'classes'
        classes.mkdir()
        subprocess.run(['javac', '-d', str(classes), *map(str, sorted((REPO / 'dtm/src').glob('*.java')))],
                       check=True, cwd=directory)
        server_port, aux_port = port(), port()
        while aux_port == server_port:
            aux_port = port()
        config = configuration(directory, spool, server_port, aux_port, slots)
        with (directory / 'console.log').open('w') as console:
            service = subprocess.Popen(['java', '-cp', str(classes), 'dTMServer', f'-config={config}',
                                        f'-native-pilot-root={spool}'], cwd=directory,
                                       stdout=console, stderr=subprocess.STDOUT)

            def stop_scheduler():
                if service.poll() is None:
                    service.terminate()
                service.wait(timeout=10)

            def ready():
                if service.poll() is not None:
                    raise AssertionError('Java scheduler exited')
                try:
                    return exchange(server_port, 'DUMPPOOLSTATE%Default').startswith('CURPOOLSTATE')
                except OSError:
                    return False
            try:
                wait_until('Java scheduler', ready)
                evidence = exercise(directory, spool, server_port, stop_scheduler, slots)
            except Exception:
                for name in ('console.log', 'scheduler.log', 'scheduler.err'):
                    path = directory / name
                    if path.exists():
                        print(path.read_text(), file=sys.stderr)
                raise
            finally:
                stop_scheduler()
        print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
