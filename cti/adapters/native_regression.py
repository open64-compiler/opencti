"""Translate pinned regression options into independent native phase recipes."""

from pathlib import PurePosixPath
import json
import posixpath
import re
import shlex

from .regression_suite import Extension
from .regression_catalog import fail, path_name, raw_option, stem_of
from ..snapshots import INPUT_ROOT, OUTPUT_ROOT

FAILURES = {'compile': ('CompileErr', 'LongCompilation'), 'link': ('LinkErr', 'LongLinking'),
            'run': ('ExecErr', 'LongExec'), 'compare': ('CompareInternalError', 'LongExec'),
            'setup': ('PreRunHookError', 'LongExec'), 'aux-build': ('AuxiliaryBuildError', 'LongCompilation'),
            'post-run': ('PostRunHookError', 'LongExec'), 'collect': ('CollectionError', 'LongExec'),
            'pgo-instrument': ('CompileErr', 'LongCompilation'), 'pgo-link': ('LinkErr', 'LongLinking'),
            'pgo-train': ('ProfileTrainingError', 'LongExec'), 'pgo-save': ('CollectionError', 'LongExec')}
PGO_PHASES = ('pgo-instrument', 'pgo-link', 'pgo-train', 'pgo-save')
REPLAY_COMPILE_PHASES = ('setup', 'aux-build', *PGO_PHASES, 'compile', 'link')


def stage(name, commands, seconds, mode='checked', **fields):
    failure, timeout_tag = FAILURES[name]
    return {'name': name, 'argv': commands, 'timeout': seconds, 'mode': mode,
            'failure': failure, 'timeout_tag': timeout_tag, **fields}


class Options:
    def __init__(self, test):
        self.values = test['options']
        self.identity = test['id']
        self.compiler_flags = test.get('launch_flags', ())
        self.timeout_cap = test.get('phase_timeout_seconds', 25)

    def value(self, name, default=''):
        return raw_option(self.values, name, default)

    def tokens(self, name):
        try:
            return shlex.split(self.value(name))
        except ValueError as exc:
            fail('invalid_flag', f"{self.identity}: invalid {name} ({exc})")

    def yes(self, name, default=False):
        return self.value(name, 'true' if default else 'false').lower() == 'true'

    def timeout(self):
        limit = self.value('LIMIT_OPTIONS')
        if limit:
            match = re.fullmatch(r'-s\s*(\d+)', limit)
            if not match or int(match[1]) <= 0:
                fail('unsupported_timeout', f'{self.identity}: unsupported LIMIT_OPTIONS')
            return min(self.timeout_cap, int(match[1]))
        minutes = self.value('TIME_LIMIT', '1')
        if not minutes.isdigit() or not int(minutes):
            fail('invalid_timeout', f'{self.identity}: expected a positive integer TIME_LIMIT')
        return min(self.timeout_cap, int(minutes) * 60)

    def flags(self):
        data = self.value('DATA_MODE')
        mapped = dict(item.split('/', 1) for item in self.tokens('DATA_MODE_MAPPING') if '/' in item)
        if data.startswith('+DD') and data not in mapped:
            fail('unmapped_data_mode', f'{self.identity}: provide a native DATA_MODE_MAPPING for {data}')
        level = self.value('OPT_LEVEL')
        flags = shlex.split(mapped.get(data, data))
        if level:
            flags.append(f"{self.value('CTI_OPT_SIGN', '-')}O{level}")
        return [*flags, *self.compiler_flags]

    def environment(self):
        keys = ('PATH', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH', 'OMP_NUM_THREADS', 'CC', 'CXX', 'FC', 'CTI_HOME',
                'CTI_GROUPS', 'CTI_TARGET_OS', 'CTI_TARGET_ARCH', 'CTI_TARGET_COMPILER', 'CTI_TOOLDIR')
        return {**{key: self.value(key) for key in keys if key in self.values},
                'OPENCTI_DEPENDENCIES': INPUT_ROOT + '/dependencies', 'OPENCTI_INITIAL_WORK': INPUT_ROOT + '/initial-work'}


def master_file(entries, unit, stem, suffix, qualifiers, opts):
    basename = '.'.join([stem, *(opts.value(key) for key in opts.tokens(qualifiers) if opts.value(key)), suffix])
    if '/' in basename:
        fail('unsupported_master', f'{opts.identity}: invalid qualified master name')
    path_name(basename)
    for folder in opts.tokens('MASTER_FILE_PATH'):
        if folder.startswith(INPUT_ROOT + '/'):
            path = posixpath.normpath(folder.removeprefix(INPUT_ROOT + '/') + '/' + basename)
        elif folder.startswith('/'):
            fail('unsupported_master', f'{opts.identity}: master directory is outside the pinned packet')
        else:
            path = posixpath.normpath(f'groups/{unit}/Src/{folder}/{basename}')
        path_name(path)
        if path in entries and entries[path].data is not None:
            return path
    return None


def comparator(opts, key, fallback):
    return helper(opts.value(key, fallback) or fallback, opts.identity)


def helper(command, test, *, native_only=False):
    if not command or '/' not in command:
        command = '/opt/cti/Scripts/utils/' + command
    elif not command.startswith('/'):
        command = posixpath.normpath('/opt/cti/Scripts/utils/' + command)
    if not command.startswith(('/opt/cti/Scripts/utils/', INPUT_ROOT + '/')):
        fail('unsupported_helper', f'{test}: helper is outside the pinned image or packet')
    if native_only:
        if command.endswith('.pl') or not command.startswith(INPUT_ROOT + '/'):
            fail('unsupported_native_helper', f'{test}: capture a non-Perl helper in the native input packet')
        return [command]
    stock = '/opt/cti/Scripts/utils/'
    name, extension = posixpath.splitext(command.removeprefix(stock))
    stock_names = {'diffCompare', 'errDiff', 'outDiff', 'HPT/hptDiffCompare', 'HPT/hptErrDiff', 'HPT/hptOutDiff'}
    if command.startswith(stock) and name in stock_names and extension in ('.pl', '.py'):
        python = stock + name + '.py'
        perl = stock + name + '.pl'
        # The worker image is pinned. Older images supply the stock Perl
        # wrappers and current images supply executable Python names.
        dispatch = 'if [ -x "$1" ]; then helper=$1; shift 2; exec "$helper" "$@"; fi; shift; exec /usr/bin/perl "$@"'
        return ['/bin/sh', '-ec', dispatch, 'opencti-stock-comparator', python, perl]
    return ['/usr/bin/perl', command] if command.endswith('.pl') else [command]


def output_comparison(test, entries, opts, output, stem, timeout, baseline, *, native_only=False):
    source = master_file(entries, test['unit'], stem, output.rsplit('.', 1)[1], 'RUNTIME_OUTPUT_QUALIFIERS', opts)
    if source is None and not opts.yes('OUTPUT_MASTER_EMPTY'):
        return stage('compare', [], timeout, failure='NoMasterOut')
    baseline[stem + '.out.master'] = source
    if native_only:
        comparator_name = opts.value('OUTPUT_COMPARE_SCRIPT', 'outDiff.pl') or 'outDiff.pl'
        if comparator_name not in ('outDiff.pl', 'outDiff.py', '/opt/cti/Scripts/utils/outDiff.pl',
                                   '/opt/cti/Scripts/utils/outDiff.py') or opts.tokens('OUTPUT_FILTERS'):
            fail('unsupported_native_compare', f'{test["id"]}: custom comparison or filters require a qualified adapter')
        command = ['/bin/bash', '-c', 'LC_ALL=C /usr/bin/diff -w -- "$1" "$2" > "$1.diff"',
                   'opencti-diff', output, stem + '.out.master']
        return stage('compare', [command], timeout, 'exit_compare', suffix='compare-out')
    compare = comparator(opts, 'OUTPUT_COMPARE_SCRIPT', 'outDiff.pl')
    commands = []
    filters = opts.tokens('OUTPUT_FILTERS')
    previous = stem + '.raw.' + output.rsplit('.', 1)[1]
    if filters:
        commands.append(['/bin/cp', '--', output, previous])
        for index, name in enumerate(filters, 1):
            filtered = f'{output}.filt.{index}'
            command = shlex.join([*helper(name, test['id']), previous]) + ' > ' + shlex.quote(filtered)
            commands.append(['/bin/bash', '-ec', command])
            previous = filtered
        commands.append(['/bin/cp', '--', previous, output])
    commands.append([*compare, test['name'], output, stem + '.out.master'])
    return stage('compare', commands, timeout, 'compare', suffix='compare-out', difference='DiffPgmOut')


def qualified_comparison(phase, filters, output, master):
    previous = output
    commands = []
    for index, helper_path in enumerate(filters, 1):
        filtered = f'{output}.filter-{index}'
        commands.append(['/bin/bash', '-ec', '"$1" "$2" > "$3"', 'opencti-filter', helper_path, previous, filtered])
        previous = filtered
    commands.append(['/bin/bash', '-c', 'LC_ALL=C /usr/bin/diff -w -- "$1" "$2" > "$3"',
                     'opencti-diff', previous, master, output + '.diff'])
    return {**phase, 'argv': commands, 'mode': 'filtered_compare'}


def gcc_pgo(test, opts, files, stem, objects, phases):
    """A single-source GCC instrument, train and use workflow."""
    if (objects != [stem + '.o'] or [phase['name'] for phase in phases] != ['compile', 'link', 'run', 'compare']
            or any(phase['mode'] != 'checked' for phase in phases[:3]) or phases[2].get('stdin')
            or opts.value('FLOW_DATA')):
        fail('unsupported_pgo_case', f'{test["id"]}: GCC PGO needs one checked C build, run and comparison without redirected stdin')
    compile_phase, link, run, _ = phases
    compile_argv = compile_phase['argv'][0]
    link_argv = link['argv'][0]
    if any(flag.startswith(('-fprofile', '-fauto-profile', '-fbranch-probabilities', '-ftest-coverage',
                            '-fcoverage', '-fcondition-coverage', '-fpath-coverage')) or flag == '--coverage'
           for flag in compile_argv[1:] + link_argv[1:]):
        fail('unsupported_pgo_case', f'{test["id"]}: profile instrumentation belongs to the declared stages')
    directory = stem + '.pgo-data'
    profile = f'{directory}/{stem}.gcda'
    saved = [stem + '.pgo-instrumented', stem + '.pgo-instrumented.o']
    generated = {directory, *saved, stem + '.pgo-training.out', *(f'{stem}.{name}.sh' for name in PGO_PHASES)}
    if generated & {destination for _, destination in files}:
        fail('source_collision', f'{test["id"]}: staged file overlaps PGO evidence')
    generate = '-fprofile-generate=' + directory
    use = '-fprofile-use=' + directory
    path_prefix = f'-fprofile-prefix-path={OUTPUT_ROOT}/work/{test["unit"]}'

    def with_flags(argv, *flags):
        return [argv[0], *flags, *argv[1:]]

    compile_phase['argv'] = [with_flags(compile_argv, use, path_prefix, '-Werror=missing-profile', '-Werror=coverage-mismatch')]
    compile_phase['outputs'] = objects
    link['argv'] = [with_flags(link_argv, use)]
    link['outputs'] = [stem]
    seconds = opts.timeout()
    prefix = [
        stage('pgo-instrument', [with_flags(compile_argv, generate, path_prefix)], seconds, compiler_phase=True, outputs=objects),
        stage('pgo-link', [with_flags(link_argv, generate)], seconds, outputs=[stem]),
        stage('pgo-train', run['argv'], seconds, output=stem + '.pgo-training.out', outputs=[profile]),
        stage('pgo-save', [['/bin/cp', '--', stem, saved[0]], ['/bin/cp', '--', objects[0], saved[1]]],
              seconds, outputs=saved),
    ]
    return prefix + phases


def link_command(test, opts, flags, binary, objects, unit_source):
    frontend = test['sources'][0]['frontend']
    override = opts.value('ALT_LINK_COMPILER')
    options = opts.tokens('ALT_LINK_COMP_OPTIONS' if override else frontend + '_OPTIONS')
    libpaths = [path if path.startswith('-L') else '-L' + (path if path.startswith('/') else f'{unit_source}/{path}')
                for path in opts.tokens('LIBS_PATH')]
    return [override or opts.value(frontend), *options, *flags, '-o', './' + binary,
            *objects, *libpaths, *opts.tokens('LIBS')]


ASSEMBLY_CHECK = """
from collections import Counter
import json
from pathlib import Path
import sys

tokens = (line.split(maxsplit=1) for line in Path(sys.argv[1]).read_text().splitlines())
counts = Counter(parts[0] for parts in tokens if parts)
ok = True
for rule in json.loads(sys.argv[2]):
    mnemonic = rule["mnemonic"]
    expected = rule["count"]
    observed = counts[mnemonic]
    print(f"{mnemonic}: expected {expected}, observed {observed}")
    ok = ok and expected == observed
sys.exit(0 if ok else 1)
"""


def regression_recipe(test, entries, *, native_only=False):
    opts = Options(test)
    unit, name = test['unit'], test['name']
    stem = stem_of(name)
    files = [[item['path'], PurePosixPath(item['path']).name] for item in test['sources'] + test['auxiliary']]
    if len({dest for _, dest in files}) != len(files):
        fail('source_collision', f'{test["id"]}: duplicate work file basename')
    declared = Extension(test, entries, files) if test.get('regression_extension') else None
    if declared and not native_only:
        declared.invalid('requires native-only options')
    if declared and (opts.value('ALT_LINK_COMPILER') or opts.value('RUN_TESTS_EXEC_EXTENSION')
                     or opts.value('OUTPUT_MASTER_SUFFIX', 'out') != 'out'):
        declared.invalid('use the declared compiler for linking and the standard executable and output names')
    if opts.value('SIMULATOR') or opts.value('TEST_AUXMODDIR') or any(opts.value(key) for key in (
            'PRE_RUN_HOOKS', 'POST_RUN_HOOKS', 'PRE_COMPILE_HOOKS', 'RUN_TESTS_HOOKS',
            'PRE_ITERATION_HOOKS', 'POST_ITERATION_HOOKS')):
        fail('unsupported_regression', f'{test["id"]}: simulator, auxiliary module, or hook needs the legacy route')
    timeout = opts.timeout()
    flags = opts.flags()
    unit_source = f'{INPUT_ROOT}/groups/{unit}/Src'
    include = ['-I' + (path if path.startswith('/') else f'{unit_source}/{path}') for path in opts.tokens('INCLUDE_PATH')]
    objects = []
    compile_commands = []
    for source in test['sources']:
        filename = PurePosixPath(source['path']).name
        frontend = source['frontend']
        compiler = opts.value(frontend)
        if not compiler or compiler == '/bin/false':
            fail('compiler_unavailable', f'{test["id"]}: specify a pinned {frontend} compiler')
        target = stem_of(filename) + '.o'
        objects.append(target)
        compile_commands.append([compiler, *opts.tokens(frontend + '_OPTIONS'), *flags, '-c', *include, filename])
    if len(set(objects)) != len(objects):
        fail('object_collision', f'{test["id"]}: multiple sources map to one object file')

    mode = 'negative' if opts.yes('CT_NEG') else 'checked'
    if not opts.yes('CT_CHECK_EXIT', True):
        fail('unsupported_regression', f'{test["id"]}: disabled compile exit checks require the legacy route')
    phases = []
    baseline = {}
    filters = []
    post_run = None
    if declared:
        pre_compile = declared.hook('pre_compile')
        post_run = declared.hook('post_run')
        auxiliary = declared.auxiliary()
        filters = declared.filters()
        diagnostic = declared.diagnostic()
        reserved = {dest for _, dest in files} | set(objects) | {stem}
        work_outputs = {stem + suffix for suffix in ('.env', '.err', '.err.master', '.out', '.out.master',
                        '.out.diff', '.out.1', '.out.2')}
        work_outputs.update(f'{stem}.{suffix}.sh' for suffix in ('setup', 'aux-build', 'compile', 'link',
                                                                'run', 'post-run', 'compare-out'))
        work_outputs.update(f'{stem}.out.filter-{number}' for number in range(1, len(filters) + 1))
        if work_outputs & reserved or {stem} & {destination for _, destination in files}:
            declared.invalid('staged files collide with generated commands or evidence')
        for hook in (pre_compile, post_run):
            if hook:
                _, generated = hook
                if any(name in reserved or name.startswith(stem + '.') for name in generated):
                    declared.invalid('hook output collides with a captured input or reserved test file')
                reserved.update(generated)
        if pre_compile:
            argv, generated = pre_compile
            phases.append(stage('setup', [argv], timeout, outputs=generated))
        if auxiliary:
            targets = [stem_of(name) + '.o' for name in auxiliary]
            if any(target in reserved for target in targets):
                declared.invalid('auxiliary object collides with a work file')
            compiler = compile_commands[0][0]
            commands = [[compiler, *opts.tokens('CC_OPTIONS'), *flags, '-c', *include, './' + name, '-o', target]
                        for name, target in zip(auxiliary, targets)]
            phases.append(stage('aux-build', commands, timeout, outputs=targets, compiler_phase=True))
            objects.extend(targets)
        if diagnostic:
            if (len(compile_commands) != 1 or post_run or filters or mode != 'checked'
                    or test.get('compile_only') or opts.yes('CT_DIFF')):
                declared.invalid('diagnostic comparison needs one primary compile and no runtime comparison')
            source, exit_code, phase = diagnostic
            master = stem + '.err.master'
            if master in reserved:
                declared.invalid('diagnostic baseline collides with a work file')
            baseline[master] = source
            commands = compile_commands
            if phase == 'link':
                if (pre_compile or auxiliary or test['auxiliary'] or not opts.yes('LINK_TESTS', True)
                        or not opts.yes('LINK_TESTS_EXE', True)):
                    declared.invalid('link diagnostics require a primary compile, an executable link, and no hooks or auxiliary sources')
                phases.append(stage('compile', compile_commands, timeout, compiler_phase=True, outputs=objects))
                commands = [link_command(test, opts, flags, stem, objects, unit_source)]
            phases.append(stage(phase, commands, timeout, 'diagnostic_baseline', compiler_phase=True,
                                diagnostic={'baseline': master, 'exit_code': exit_code}))
            return {'unit': unit, 'stem': stem, 'files': files, 'environment': opts.environment(),
                    'baseline': baseline, 'phases': phases}
    assembly = declared.spec.get("assembly") if declared else None
    if assembly is not None:
        if not test.get("compile_only") or len(compile_commands) != 1 or mode != "checked":
            declared.invalid("assembly checks require one checked C compile and no runtime phases")
        rules = json.dumps(assembly, sort_keys=True, separators=(",", ":"))
        filename = stem + ".s"
        if filename in {destination for _, destination in files}:
            declared.invalid("generated assembly would overwrite a captured input")
        source = PurePosixPath(test["sources"][0]["path"]).name
        compile_commands.append([compile_commands[0][0], *opts.tokens("CC_OPTIONS"), *flags,
                                 "-S", *include, source, "-o", filename])
        compile_commands.append(["/usr/bin/python3", "-c", ASSEMBLY_CHECK, filename, rules])
        objects.append(filename)
    phases.append(stage('compile', compile_commands, timeout, mode, unexpected='CompileBadPass',
                        **({'compiler_phase': True} if declared else {})))
    if test.get('compile_only') and mode == 'checked':
        phases[-1]['outputs'] = objects
    if mode == 'negative' or test.get('compile_only'):
        if declared and declared.spec.get('pgo'):
            declared.invalid('GCC PGO requires a checked runtime comparison')
        if declared and (post_run or filters):
            declared.invalid('runtime hooks and filters require a runnable case')
        return {'unit': unit, 'stem': stem, 'files': files, 'environment': opts.environment(), 'phases': phases}
    run = opts.yes('RUN_TESTS', True)
    if declared and ((post_run and not run) or (filters and (
            not run or not opts.yes('OUTPUT_COMPARE', True) or opts.yes('RUN_TESTS_NEG')))):
        declared.invalid('runtime hooks and filters require their corresponding execution and comparison phases')
    extension = opts.value('RUN_TESTS_EXEC_EXTENSION')
    binary = path_name(stem + ('.' + extension if extension else ''))
    if opts.yes('LINK_TESTS', True):
        if not run and not opts.yes('LINK_TESTS_EXE'):
            fail('unsupported_link_target', f'{test["id"]}: shared-library link requires the legacy route')
        phases.append(stage('link', [link_command(test, opts, flags, binary, objects, unit_source)], timeout,
                            'negative' if opts.yes('LT_NEG') else 'checked', unexpected='LinkBadPass'))
    elif run:
        fail('unsupported_link_target', f'{test["id"]}: run requires its linked executable')
    if opts.yes('CT_DIFF'):
        fail('unsupported_regression', f'{test["id"]}: compiler diagnostic comparison needs the legacy route')

    environment = opts.environment()
    if run:
        mode = 'checked' if opts.yes('RUN_TESTS_CHECK_EXIT') else 'unchecked'
        if opts.yes('RUN_TESTS_NEG') and mode == 'checked':
            mode = 'negative'
        stdin = opts.value('RUN_STDIN_INPUT')
        if stdin:
            environment['OPENCTI_STDIN'] = PurePosixPath(stdin).name
        output = stem + '.' + path_name(opts.value('OUTPUT_MASTER_SUFFIX', 'out'))
        phases.append(stage('run', [['./' + binary, *opts.tokens('RUN_OPTIONS')]], timeout, mode,
                            output=output, stdin=bool(stdin), pad=opts.yes('RUN_TESTS_PAD_OUTPUT', True),
                            echo_exit=opts.yes('RUN_TESTS_ECHO_EXIT'), unexpected='ExecBadPass'))
        if post_run:
            argv, generated = post_run
            phases.append(stage('post-run', [argv], timeout, outputs=generated))
        if opts.yes('OUTPUT_COMPARE', True) and not opts.yes('RUN_TESTS_NEG'):
            comparison = output_comparison(test, entries, opts, output, stem, timeout, baseline,
                                           native_only=native_only)
            if declared and not comparison['argv']:
                fail('missing_regression_dependency', f'{test["id"]}: required output baseline')
            if filters:
                comparison = qualified_comparison(comparison, filters, output, stem + ".out.master")
            phases.append(comparison)
    if declared and declared.spec.get('pgo'):
        phases = gcc_pgo(test, opts, files, stem, objects, phases)
    return {'unit': unit, 'stem': stem, 'files': files, 'baseline': baseline, 'environment': environment, 'phases': phases}
