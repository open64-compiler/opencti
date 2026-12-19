"""Native recipes for existing make wrappers and external script invokers."""

from pathlib import PurePosixPath

from .native_regression import Options, helper, output_comparison, stage
from .regression_catalog import fail, path_name, stem_of
from ..snapshots import INPUT_ROOT, OUTPUT_ROOT


# Run under the normal bounded setup phase on the approved worker. Keep the
# collector's output out of the script's comparison stream.
VERIFY_COLLECTION = """
import subprocess, sys, tempfile
hook, source, *expected = sys.argv[1:]
with tempfile.TemporaryFile() as out:
    subprocess.run([hook, source], cwd=source, stdout=out, check=True)
    out.seek(0)
    data = out.read(8193)
    if len(data) > 8192 or sorted(data.decode().split()) != expected:
        raise SystemExit("Script collector disagrees with pinned TESTS")
"""


def tree_files(entries, unit, subdir=None):
    root = f'groups/{unit}/Src/' + (subdir + '/' if subdir is not None else '')
    return [[name, name.removeprefix(root)] for name in sorted(entries) if name.startswith(root)]


def application_recipe(test, entries, *, native_only=False):
    opts = Options(test)
    unit, stem = test['unit'], test['name']
    files = tree_files(entries, unit)
    wrapper = opts.value('MAKEWRAPPER')
    names = {destination for _, destination in files}
    if (wrapper and path_name(wrapper) not in names) or (not wrapper and not names & {'GNUmakefile', 'makefile', 'Makefile'}):
        fail('wrapper_unavailable', f'{unit}: no configured or default make wrapper was captured')
    if opts.value('SIMULATOR') or opts.value('APP_LANG') == 'FORTRAN':
        fail('unsupported_application', f'{unit}: the simulator or Fortran application requires the legacy route')
    env = opts.environment()
    libs = opts.tokens('LIBS')
    language = opts.value('APP_LANG')
    if language:
        if language in ('CC', 'CXX'):
            libs.extend(opts.tokens(language + '_OPTIONS'))
    else:
        libs.extend(flag for key in ('CC_OPTIONS', 'CXX_OPTIONS', 'FC_OPTIONS') for flag in opts.tokens(key))
    make_values = {key: env[key] for key in ('CC', 'CXX', 'FC') if key in env}
    if opts.value('CTI_AR'):
        make_values['AR'] = opts.value('CTI_AR')
    make_values.update(EXTRA_FLAGS=' '.join(opts.flags()), EXTRA_CFLAGS=opts.value('CC_OPTIONS'),
                       EXTRA_CXXFLAGS=opts.value('CXX_OPTIONS'), EXTRA_FFLAGS=opts.value('FC_OPTIONS'),
                       EXTRA_LIBS=' '.join(libs), SIMULATOR='', GMAKEROOT='/opt/cti/Scripts/gmake', LOCAL_OPT='', OPT='')
    make_values.update({name: opts.value(name) for name in opts.tokens('UNIT_MAKEVARS') if opts.value(name)})
    command = ['/usr/bin/make' if native_only else '/usr/bin/gmake']
    if wrapper:
        command += ['-f', wrapper]
    jobs = opts.value('TEST_PARALLEL_FACTOR')
    if jobs and jobs != '0':
        if not jobs.isdigit() or not 1 <= int(jobs) <= 16:
            fail('unsupported_parallelism', f'{unit}: expected a bounded make job count')
        command += ['-j', jobs]
    args = [f'{key}={value}' for key, value in make_values.items()]
    phases = []
    hooks = opts.tokens('APPLICATION_SETUP_HOOKS')
    if hooks:
        phases.append(stage('setup', [[*helper(hook, unit, native_only=native_only), unit, f'{OUTPUT_ROOT}/work/{unit}'] for hook in hooks], opts.timeout()))
    phases.append(stage('compile', [[*command, 'compile', *args]], opts.timeout()))
    if opts.yes('RUN_TESTS', True):
        generator = opts.value('APPLICATION_RUN_HOOK')
        if generator:
            script = stem + '.runhook.sh'
            run = [[*helper(generator, unit, native_only=native_only), unit, script], ['/bin/bash', './' + script]]
        else:
            run = [[*command, 'validate', *args]]
        phases.append(stage('run', run, opts.timeout(), 'marker', marker='compare.results'))
    return {'unit': unit, 'stem': stem, 'files': files, 'environment': env, 'phases': phases,
            'application': True}


def script_recipe(test, entries, *, native_only=False):
    opts = Options(test)
    unit, name = test['unit'], test['name']
    stem = stem_of(PurePosixPath(name).name)
    source = f'groups/{unit}/Src/{name}'
    directory = any(path.startswith(source + '/') for path in entries)
    if directory:
        files = tree_files(entries, unit, name)
        work_unit = f'{unit}/{name}'
    else:
        files = [[f'groups/{unit}/Src/{path_name(path)}', path] for path in (name, *opts.tokens('TEST_AUXFILES'))]
        work_unit = unit
    known = {destination for _, destination in files}
    invoker = opts.value('SCRIPT_TEST_INVOKER')
    if invoker.startswith('./'):
        local = path_name(invoker[2:])
        if local not in known:
            candidate = f'groups/{unit}/Src/{local}'
            if directory or candidate not in entries:
                fail('invoker_unavailable', f'{test["id"]}: local invoker is missing from captured work')
            files.append([candidate, local])
        command = [invoker]
    else:
        if not invoker:
            fail('invoker_unavailable', f'{test["id"]}: script invoker is missing')
        command = helper(invoker, test['id'], native_only=native_only)
    for path, _ in files:
        if path not in entries:
            fail('missing_test_input', f'The retained script input is missing: {path}')
    output = stem + '.' + path_name(opts.value('OUTPUT_MASTER_SUFFIX', 'out'))
    mode = 'checked' if opts.yes('RUN_TESTS_CHECK_EXIT') else 'unchecked'
    phases = [stage('run', [[*command, name]], opts.timeout(), mode, output=output, failure='ScriptTestFailure')]
    selection = test.get('collection', {})
    if selection.get('verify_hook'):
        source = f'{INPUT_ROOT}/groups/{unit}/Src'
        verify = ['/usr/bin/python3', '-I', '-B', '-c', VERIFY_COLLECTION,
                  selection['verify_hook'], source, *selection['tests']]
        phases.insert(0, stage('setup', [verify], min(8, opts.timeout())))
    baseline = {}
    if opts.yes('OUTPUT_COMPARE', True):
        phases.append(output_comparison(test, entries, opts, output, stem, opts.timeout(), baseline, native_only=native_only))
    return {'unit': work_unit, 'stem': stem, 'files': files, 'environment': opts.environment(), 'phases': phases,
            'baseline': baseline}
