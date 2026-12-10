# Native `Regression/lno` schedule pilot

The legacy `cti_regression.sched` consumes `cti_regression.opt`, runs every
day, and sends a broad regression campaign through the default dTM pool.
This native schedule carries over the daily cadence for just `bug15841.c`
and `bug16160.c` on local Linux ARM64 GCC. The schedule operator supplies its
wall-clock time and timezone. These are the cases with verified stock and
native verdict, command, output, and master parity in the [RC1 qualification](https://github.com/open64-compiler/opencti/tree/3333e95986c6db317b75924a276ba1d833494623/validation/native-release-cutover).

The helper captures sources, per-case settings, and masters from the exact
qualification revision. It pins the native plan against the supplied local
Docker image and writes a private, non-overwriting schedule file. It does not
register an operating-system job. Use a private store and a worker matching
the qualified ARM64 GCC image for the first run.

```sh
# From a source checkout with the pinned Git revision available.
export PYTHONPATH=.
python3 -B cti_regression/native_lno_schedule.py \
  --state-dir "$CTI_STATE" --image "$QUALIFIED_GCC_IMAGE" \
  --timezone "$SITE_TIMEZONE" --at 02:00 --config "$SCHEDULE_JSON"
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SCHEDULE_JSON" preview
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SCHEDULE_JSON" run-due
```

`preview` should list exactly the two case IDs. When the schedule is due,
`run-due` records an attempt for each case and returns a Results link. A
second call on the same local date reuses the same run. The isolated ARM64
Docker rehearsal passed both cases, retained both Git master byte sequences,
and produced one run with two attempts after two due invocations. If a site
chooses to deploy this schedule, its scheduler can invoke `run-due` periodically.

The original Perl schedule also handles other units, Open64-specific
options, dTM placement, and legacy reporting controls. Keep those routes
until their own selection, outputs, and rollback are verified. Confirm the
deployed consumers, cutover owner, and rollback operator before removing
either case from a stock campaign. Roll back by stopping new submissions
from the native trigger, reconciling existing attempt IDs, and restoring
the previously recorded stock schedule. Preserve both result stores and
retained evidence.
