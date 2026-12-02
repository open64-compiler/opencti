"""Run a captured sequence of phases in the isolated Linux worker."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tarfile

IN = Path('/cti-input')
OUT = Path('/cti-output')
INPUT = Path('/tmp/opencti/input')
WORK = Path('/tmp/opencti/output/work')
STREAM_LIMIT = 64 * 1024


def publish(name, data):
    temporary = OUT / (name + '.tmp')
    temporary.write_text(json.dumps(data, sort_keys=True) + '\n')
    temporary.replace(OUT / name)


def terminate(child):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            try:
                child.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                pass
    child.wait()


def run_command(step, stage, work, environment, timeout, index):
    stdout = OUT / f'{stage}.{index}.stdout'
    stderr = OUT / f'{stage}.{index}.stderr'
    info = {'argv': step, 'stdout': stdout.name, 'stderr': stderr.name,
            'returncode': None, 'signal': None, 'timed_out': False, 'launch_error': None}
    infile = work / environment['OPENCTI_STDIN'] if stage == 'run' and environment.get('OPENCTI_STDIN') else Path('/dev/null')
    with stdout.open('wb') as out, stderr.open('wb') as err, infile.open('rb') as incoming:
        try:
            child = subprocess.Popen(step, stdout=out, stderr=err, stdin=incoming, cwd=work,
                                     env=environment, start_new_session=True)
        except OSError as exc:
            info['launch_error'] = exc.strerror
            return info
        try:
            child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            info['timed_out'] = True
        finally:
            terminate(child)
    info['returncode'] = child.returncode
    if child.returncode < 0:
        info['signal'] = -child.returncode
    return info


def tail(path):
    with path.open('rb') as stream:
        stream.seek(max(path.stat().st_size - STREAM_LIMIT, 0))
        return stream.read(STREAM_LIMIT)


def decide(phase, steps, actual, work):
    last = steps[-1]
    mode = phase['mode']
    if last['timed_out']:
        return 'failed', phase['timeout_tag']
    if last['launch_error']:
        if mode in ('compare', 'marker'):
            return 'failed', 'CompareInternalError'
        return 'incomplete', 'PhaseUnavailable'
    rejected = last['returncode'] != 0
    if mode == 'negative':
        if rejected and last['signal'] is None:
            return 'expected_rejection', 'SuccessExec'
        return 'failed', phase['failure'] if last['signal'] else phase['unexpected']
    if mode == 'unchecked' and last['signal'] is None:
        return 'continue', None
    if rejected:
        if mode == 'compare' and len(steps) < len(phase['argv']):
            return 'failed', 'FilterInternalError'
        return 'failed', phase['failure']
    if mode == 'compare' and actual.strip():
        try:
            tag = actual.strip().decode('ascii')
        except UnicodeError:
            tag = ''
        return ('failed', phase['difference']) if tag == phase['difference'] else ('incomplete', 'UnmappedComparator')
    if mode == 'marker':
        marker = work / phase['marker']
        if marker.is_symlink() or not marker.is_file():
            return 'failed', 'ExecErr'
        if marker.stat().st_size:
            return 'failed', 'DiffPgmOut'
    return 'continue', None


def recipe(work, stem, phase):
    name = phase['name']
    script = work / f'{stem}.{phase.get("suffix", name)}.sh'
    lines = ['#!/bin/bash', 'set -e']
    if phase.get('marker'):
        lines.append('rm -f -- ' + shlex.quote(phase['marker']))
    if phase.get('output'):
        lines.append('set +e')
    for args in phase['argv']:
        lines.append(shlex.join(args))
    if phase.get('marker'):
        marker = shlex.quote(phase['marker'])
        lines.append(f'test -f {marker} && ! test -L {marker} && ! test -s {marker}')
    if phase['mode'] == 'compare':
        command = lines.pop()
        result = shlex.quote(stem + '.compare.result')
        lines += [f'{command} > {result}', f'if test -s {result}; then cat {result}; exit 1; fi']
    if phase.get('output'):
        command = lines.pop()
        out = shlex.quote(phase['output'])
        lines += [f'{command} ' + ('< "$OPENCTI_STDIN" ' if phase.get('stdin') else '') + f'> {out}.1 2> {out}.2',
                  'status=$?']
        redirect = ('printf "\\n"; ' if phase.get('pad') else '') + f'cat {out}.1 {out}.2'
        redirect += '; printf "\\n"' if phase.get('pad') else ''
        if phase.get('echo_exit'):
            redirect += f'; printf "%s exit status: %s\\n" {shlex.quote(stem)} "$status"'
        lines += [f'{{ {redirect}; }} > {out}', f'rm -f {out}.1 {out}.2', 'exit "$status"']
    script.write_text('\n'.join(lines) + '\n')
    script.chmod(0o755)


def finish(root, report):
    temporary = OUT / 'evidence.tar.tmp'
    with tarfile.open(temporary, 'w') as archive:
        for file in sorted(root.rglob('*')):
            if not file.is_symlink() and file.is_file() and file.stat().st_nlink == 1:
                archive.add(file, arcname=file.relative_to(WORK.parent), recursive=False)
    report['archive_sha256'] = hashlib.sha256(temporary.read_bytes()).hexdigest()
    temporary.replace(OUT / 'evidence.tar')
    publish('result.json', report)


def main():
    (OUT / 'started').mkdir()
    encoded = (IN / 'recipe.json').read_bytes()
    spec = json.loads(encoded)
    report = {'schema': 'opencti.phase-observation/v1', 'recipe_sha256': hashlib.sha256(encoded).hexdigest(),
              'phases': [], 'verdict': 'incomplete', 'tag': None}
    work = WORK / spec['unit']
    work.mkdir(parents=True)
    for source, destination in spec['files']:
        target = work / destination
        target.parent.mkdir(parents=True, exist_ok=True)
        incoming = INPUT / source
        if incoming.is_dir():
            target.mkdir(exist_ok=True)
        else:
            shutil.copy2(incoming, target)
    stem = spec['stem']
    baseline = spec.get('baseline')
    if baseline:
        for destination, source in baseline.items():
            target = work / destination
            target.write_bytes((INPUT / source).read_bytes() if source else b'')
            target.chmod(0o444)
    env = {**os.environ, **spec['environment']}
    (work / f'{stem}.env').write_text(''.join('export ' + k + '=' + shlex.quote(v) + '\n'
                                             for k, v in sorted(spec['environment'].items())))
    for phase in spec['phases']:
        if phase['argv']:
            recipe(work, stem, phase)
    for phase in spec['phases']:
        name = phase['name']
        if not phase['argv']:
            report.update(verdict='incomplete', tag=phase['failure'])
            break
        if phase.get('marker'):
            (work / phase['marker']).unlink(missing_ok=True)
        steps = []
        for index, argv in enumerate(phase['argv']):
            steps.append(run_command(argv, name, work, env, phase['timeout'], index))
            if steps[-1]['returncode'] != 0 or steps[-1]['timed_out']:
                break
        out = b''.join(tail(OUT / step['stdout']) for step in steps)
        err = b''.join(tail(OUT / step['stderr']) for step in steps)
        full_output = not any((OUT / step[stream]).stat().st_size > STREAM_LIMIT for step in steps
                              for stream in ('stdout', 'stderr'))
        if phase.get('output'):
            padding = b'\n' if phase.get('pad') else b''
            output = padding + out + err + padding
            if phase.get('echo_exit'):
                output += f"{stem} exit status: {steps[-1]['returncode']}\n".encode()
            (work / phase['output']).write_bytes(output)
        if name in ('compile', 'link'):
            with (work / f'{stem}.err').open('ab') as diagnostics:
                diagnostics.write(out + err)
        disposition, tag = decide(phase, steps, out, work)
        if not full_output and (phase.get('output') or phase['mode'] == 'compare') and not steps[-1]['timed_out']:
            disposition, tag = 'incomplete', 'OutputLimit'
        observed = {'phase': name, 'steps': steps, 'disposition': disposition, 'tag': tag,
                    'exit_check': phase['mode'] != 'unchecked'}
        if phase.get('marker'):
            marker = work / phase['marker']
            observed['marker_bytes'] = marker.stat().st_size if marker.is_file() and not marker.is_symlink() else None
        if tag == 'UnmappedComparator':
            observed['raw_comparator_tag'] = out.decode(errors='replace').strip()
        report['phases'].append(observed)
        publish('trace.json', report)
        if tag is not None:
            report.update(verdict='passed' if disposition == 'expected_rejection' else disposition, tag=tag)
            break
    else:
        report.update(verdict='passed', tag='SuccessExec')
    finish(work, report)


if __name__ == '__main__':
    main()
