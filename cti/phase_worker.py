"""Run a captured sequence of phases in the isolated Linux worker."""

import hashlib
import json
import os
from pathlib import Path
import resource
import shlex
import shutil
import signal
import subprocess
import tarfile
import time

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


def core_policy(limit, work):
    if not limit:
        return None, "disabled"
    try:
        pattern = Path("/proc/sys/kernel/core_pattern").read_text().strip()
        suffix = Path("/proc/sys/kernel/core_uses_pid").read_text().strip()
    except OSError:
        return None, "kernel_policy_unavailable"
    if pattern not in {"core", "core.%p"}:
        return None, "kernel_pattern_not_private"
    if resource.getrlimit(resource.RLIMIT_CORE)[1] < limit:
        return None, "worker_limit_unavailable"
    if any(work.glob("core*")):
        return None, "existing_core_path"
    return pattern == "core.%p" or suffix == "1", None


def crash_evidence(step, work, child, limit, pid_suffix, unavailable):
    compiler = Path(step[0])
    identity = {"path": str(compiler)}
    if compiler.is_absolute() and compiler.is_file() and compiler.stat().st_size <= 64 * 1024 * 1024:
        with compiler.open("rb") as stream:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(256 * 1024), b""):
                digest.update(block)
        identity["sha256"] = digest.hexdigest()
    result = {"compiler": identity, "signal": signal.Signals(-child.returncode).name}
    if unavailable:
        return {**result, "unavailable": unavailable}
    path = work / (f"core.{child.pid}" if pid_suffix else "core")
    if not valid_output(work, path.name):
        return {**result, "unavailable": "kernel_did_not_write_a_regular_core"}
    if path.stat().st_size > limit:
        path.unlink()
        return {**result, "unavailable": "capture_limit"}
    with path.open("rb") as stream:
        header = stream.read(18)
    order = "little" if len(header) > 5 and header[5] == 1 else "big"
    if not header.startswith(b"\x7fELF") or int.from_bytes(header[16:18], order) != 4:
        path.unlink()
        return {**result, "unavailable": "invalid_core_header"}
    return {**result, "artifact": path.name, "size": path.stat().st_size}


def run_command(step, stage, work, environment, timeout, index, cancellation=None, *, compiler_phase=False, core_bytes=0):
    stdout = OUT / f'{stage}.{index}.stdout'
    stderr = OUT / f'{stage}.{index}.stderr'
    info = {'argv': step, 'stdout': stdout.name, 'stderr': stderr.name,
            'returncode': None, 'signal': None, 'timed_out': False, 'launch_error': None}
    infile = work / environment['OPENCTI_STDIN'] if stage == 'run' and environment.get('OPENCTI_STDIN') else Path('/dev/null')
    pid_suffix, unavailable = core_policy(core_bytes, work)
    limits = {"preexec_fn": lambda: resource.setrlimit(resource.RLIMIT_CORE, (core_bytes, core_bytes))} if unavailable is None else {}
    with stdout.open('wb') as out, stderr.open('wb') as err, infile.open('rb') as incoming:
        try:
            child = subprocess.Popen(step, stdout=out, stderr=err, stdin=incoming, cwd=work,
                                     env=environment, start_new_session=True, **limits)
        except OSError as exc:
            info['launch_error'] = exc.strerror
            return info
        try:
            if cancellation is None:
                child.wait(timeout=timeout)
            else:
                deadline = time.monotonic() + timeout
                while child.poll() is None:
                    if cancellation():
                        info['cancelled'] = True
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        info['timed_out'] = True
                        break
                    try:
                        child.wait(timeout=min(remaining, 0.1))
                    except subprocess.TimeoutExpired:
                        continue
        except subprocess.TimeoutExpired:
            info['timed_out'] = True
        finally:
            terminate(child)
    info['returncode'] = child.returncode
    if child.returncode < 0:
        info['signal'] = -child.returncode
        if compiler_phase and not (info.get('cancelled') or info['timed_out']):
            info['crash'] = crash_evidence(step, work, child, core_bytes, pid_suffix, unavailable)
    return info


def tail(path):
    with path.open('rb') as stream:
        stream.seek(max(path.stat().st_size - STREAM_LIMIT, 0))
        return stream.read(STREAM_LIMIT)


def valid_output(work, name):
    path = work / name
    return (path.resolve().is_relative_to(work) and not path.is_symlink() and path.is_file()
            and path.stat().st_nlink == 1 and path.stat().st_size > 0)


def decide(phase, steps, actual, work, stderr=b""):
    last = steps[-1]
    mode = phase['mode']
    if last.get('cancelled'):
        return 'cancelled', 'Cancelled'
    if last['timed_out']:
        return 'failed', phase['timeout_tag']
    if last['launch_error']:
        if mode in ('compare', 'marker'):
            return 'failed', 'CompareInternalError'
        return 'incomplete', 'PhaseUnavailable'
    rejected = last['returncode'] != 0
    if phase.get('compiler_phase') and rejected and (last['signal'] is not None
            or b'internal compiler error:' in stderr.lower()
            or b'### Assertion failure' in stderr or b'Segmentation fault in ' in stderr
            or b'Signal: Illegal instruction in ' in stderr
            or (mode == 'diagnostic_baseline' and phase['name'] == 'link'
                and (b'terminated with signal' in stderr.lower() or b'linker command failed due to signal' in stderr.lower()))):
        return 'failed', 'CompilerCrash'
    if mode == 'diagnostic_baseline':
        expected = phase['diagnostic']
        if not rejected:
            return 'failed', 'LinkBadPass' if phase['name'] == 'link' else 'CompileBadPass'
        if last['returncode'] == expected['exit_code'] and stderr == (work / expected['baseline']).read_bytes():
            return 'expected_rejection', 'SuccessExec'
        return 'failed', 'DiagnosticMismatch'
    if mode == 'diagnostic':
        expected = phase['diagnostic']
        if not rejected:
            return 'failed', 'CompileBadPass'
        if expected['stderr_contains'].encode() in stderr and last['returncode'] == expected.get('exit_code', last['returncode']):
            return 'expected_rejection', 'SuccessExec'
        return 'failed', 'DiagnosticMismatch'
    if mode == 'filtered_compare' and rejected and len(steps) < len(phase['argv']):
        return 'failed', 'FilterInternalError'
    if mode in ('exit_compare', 'filtered_compare') and rejected:
        mismatch = len(steps) == len(phase['argv']) and last['returncode'] == 1
        return 'failed', 'DiffPgmOut' if mismatch else 'CompareInternalError'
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
    if any(not valid_output(work, name) for name in phase.get('outputs', ())):
        return 'failed', 'MissingPhaseOutput'
    return 'continue', None


def recipe(work, stem, phase):
    name = phase['name']
    script = work / f'{stem}.{phase.get("suffix", name)}.sh'
    lines = ['#!/bin/bash', 'set -e']
    outputs = phase.get('outputs', [])
    if outputs:
        parents = sorted({str(Path(output).parent) for output in outputs if Path(output).parent != Path('.')})
        if parents:
            lines.append('mkdir -p -- ' + shlex.join(parents))
        lines.append('rm -f -- ' + shlex.join(outputs))
    if phase.get('marker'):
        lines.append('rm -f -- ' + shlex.quote(phase['marker']))
    if phase.get('output'):
        lines.append('set +e')
    for args in phase['argv']:
        lines.append(shlex.join(args))
    if phase.get('marker'):
        marker = shlex.quote(phase['marker'])
        lines.append(f'test -f {marker} && ! test -L {marker} && ! test -s {marker}')
    if phase['mode'] == 'diagnostic_baseline':
        command = lines.pop()
        diagnostic = phase['diagnostic']
        err = shlex.quote(stem + '.err')
        master = shlex.quote(diagnostic['baseline'])
        lines += ['set +e', f'{command} 2> {err}', 'status=$?', 'set -e',
                  f'test "$status" -eq {diagnostic["exit_code"]}', f'/usr/bin/cmp -s -- {err} {master}']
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
        lines += [f'{{ {redirect}; }} > {out}', f'rm -f {out}.1 {out}.2']
        lines.append('test "$status" -eq 0 || exit "$status"' if outputs else 'exit "$status"')
    for output in outputs:
        artifact = shlex.quote(output)
        lines.append(f'test -f {artifact} && ! test -L {artifact} && test -s {artifact} || exit 1')
    script.write_text('\n'.join(lines) + '\n')
    script.chmod(0o755)


def finish(root, report, capture_limit=8 * 1024 * 1024):
    temporary = OUT / 'evidence.tar.tmp'
    regular = {file for file in root.rglob('*')
               if not file.is_symlink() and file.is_file() and file.stat().st_nlink == 1}
    if sum(file.stat().st_size for file in regular) > capture_limit:
        report.update(verdict="incomplete", tag="ArtifactLimit")
        publish("trace.json", report)
        return
    with tarfile.open(temporary, 'w') as archive:
        for file in sorted(regular):
            archive.add(file, arcname=file.relative_to(WORK.parent), recursive=False)
        for file in sorted(root.rglob('*')):
            if file.is_symlink():
                link = os.readlink(file)
                target = Path(os.path.normpath(file.parent / link))
                if not os.path.isabs(link) and target in regular:
                    archive.add(file, arcname=file.relative_to(WORK.parent), recursive=False)
                else:
                    report.setdefault("omitted_links", []).append(file.relative_to(root).as_posix())
    if temporary.stat().st_size > capture_limit:
        temporary.unlink()
        report.update(verdict="incomplete", tag="ArtifactLimit")
        publish("trace.json", report)
        return
    checksum = hashlib.sha256()
    with temporary.open("rb") as stream:
        for block in iter(lambda: stream.read(256 * 1024), b""):
            checksum.update(block)
    report['archive_sha256'] = checksum.hexdigest()
    temporary.replace(OUT / 'evidence.tar')
    publish('result.json', report)


def publish_progress(digest, events, name, state):
    events.append({"phase": name, "state": state})
    try:
        publish("progress.json", {"recipe_sha256": digest, "events": events})
    except OSError:
        # Progress is advisory. The verified result and capture are written separately.
        pass


def main(cancellation=None, base_environment=None, *, live_progress=False):
    (OUT / 'started').mkdir()
    encoded = (IN / 'recipe.json').read_bytes()
    spec = json.loads(encoded)
    report = {'schema': 'opencti.phase-observation/v1', 'recipe_sha256': hashlib.sha256(encoded).hexdigest(),
              'phases': [], 'verdict': 'incomplete', 'tag': None}
    work = WORK / spec['unit']
    work.mkdir(parents=True)
    staged = {INPUT / source: work / destination for source, destination in spec['files']}
    links = []
    for incoming, target in staged.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if incoming.is_symlink():
            dependency = staged.get(incoming.resolve(strict=True))
            if dependency is None or not dependency.resolve().is_relative_to(work):
                raise ValueError(f"Missing staged link dependency: {incoming}")
            links.append((target, dependency))
        elif incoming.is_dir():
            target.mkdir(exist_ok=True)
        else:
            shutil.copy2(incoming, target)
    for target, dependency in links:
        target.symlink_to(os.path.relpath(dependency, target.parent))
    stem = spec['stem']
    baseline = spec.get('baseline')
    if baseline:
        for destination, source in baseline.items():
            target = work / destination
            target.write_bytes((INPUT / source).read_bytes() if source else b'')
            target.chmod(0o444)
    inherited = os.environ if base_environment is None else base_environment
    env = {**inherited, **spec['environment']}
    (work / f'{stem}.env').write_text(''.join('export ' + k + '=' + shlex.quote(v) + '\n'
                                             for k, v in sorted(spec['environment'].items())))
    for phase in spec['phases']:
        if phase['argv']:
            recipe(work, stem, phase)
    extra = {} if cancellation is None else {'cancellation': cancellation}
    progress = []
    for phase in spec['phases']:
        name = phase['name']
        if cancellation is not None and cancellation():
            report.update(verdict='cancelled', tag='Cancelled')
            break
        if not phase['argv']:
            report.update(verdict='incomplete', tag=phase['failure'])
            break
        if phase.get('marker'):
            (work / phase['marker']).unlink(missing_ok=True)
        for output in phase.get('outputs', ()):
            (work / output).parent.mkdir(parents=True, exist_ok=True)
            (work / output).unlink(missing_ok=True)
        steps = []
        settings = dict(extra)
        if phase.get('compiler_phase') and spec.get('core_bytes'):
            settings.update(compiler_phase=True, core_bytes=spec['core_bytes'])
        if live_progress:
            publish_progress(report['recipe_sha256'], progress, name, 'running')
        started = time.monotonic_ns()
        for index, argv in enumerate(phase['argv']):
            steps.append(run_command(argv, name, work, env, phase['timeout'], index, **settings))
            if steps[-1]['returncode'] != 0 or steps[-1]['timed_out'] or steps[-1].get('cancelled'):
                break
        elapsed_ms = (time.monotonic_ns() - started) // 1_000_000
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
            diagnostics = work / f'{stem}.err'
            if phase['mode'] == 'diagnostic_baseline':
                diagnostics.write_bytes(err)
            else:
                with diagnostics.open('ab') as stream:
                    stream.write(out + err)
        disposition, tag = decide(phase, steps, out, work, err)
        if (not full_output and (phase.get('output') or phase['mode'] in {'compare', 'diagnostic', 'diagnostic_baseline'})
                and disposition != 'cancelled' and not steps[-1]['timed_out']):
            disposition, tag = 'incomplete', 'OutputLimit'
        observed = {'phase': name, 'steps': steps, 'disposition': disposition, 'tag': tag,
                    'exit_check': phase['mode'] != 'unchecked', 'elapsed_ms': elapsed_ms}
        if phase.get('compiler_phase'):
            if steps[-1].get('crash'):
                observed['crash'] = steps[-1]['crash']
            if steps[-1]['signal'] is not None:
                observed['process_signal_name'] = signal.Signals(steps[-1]['signal']).name
            if b'Segmentation fault in ' in err:
                observed['diagnostic_signal'] = 'SIGSEGV'
            elif b'Signal: Illegal instruction in ' in err:
                observed['diagnostic_signal'] = 'SIGILL'
        if 'outputs' in phase:
            observed['outputs'] = {name: (work / name).stat().st_size if valid_output(work, name) else None
                                   for name in phase['outputs']}
        if phase.get('marker'):
            marker = work / phase['marker']
            observed['marker_bytes'] = marker.stat().st_size if marker.is_file() and not marker.is_symlink() else None
        if tag == 'UnmappedComparator':
            observed['raw_comparator_tag'] = out.decode(errors='replace').strip()
        report['phases'].append(observed)
        publish('trace.json', report)
        if live_progress:
            publish_progress(report['recipe_sha256'], progress, name, disposition)
        if tag is not None:
            report.update(verdict='passed' if disposition == 'expected_rejection' else disposition, tag=tag)
            break
    else:
        report.update(verdict='passed', tag='SuccessExec')
    finish(work, report, spec.get("capture_limit", 8 * 1024 * 1024))


if __name__ == '__main__':
    main(live_progress=True)
