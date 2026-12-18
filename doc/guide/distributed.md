# Distributed testing and web operations

[Documentation home](index.md)

## dTM responsibilities

The Java Distributed Test Manager assigns unit tasks to worker machines, tracks machine load, and manages performance-machine locks. Local `TM.pl -nod` execution bypasses this service. The Classic client and server launcher are [dtm/bin/dtm.py](../../dtm/bin/dtm.py); server sources are in `dtm/src`. Invoke the client with `dtm.py classic` followed by the Classic flags.

Configure the installation first. The [XML configuration](../../dtm/conf/dTM_conf.xml) defines the server, machines, pools, and users. Its internal DTD specifies element ordering; preserve that order when editing.

| Setting | Shipped template/default |
| --- | --- |
| Server and auxiliary ports | `6969`, `6968` via configuration prompts |
| Load-monitor port | `5010` |
| Worker scratch directory | `/tmp/dTM` |
| Pools | `Default` and `Performance`, with placeholder hosts |
| Server logs | `dtm/log/server.log`, `dtm/log/error.log` after configuration |
| Remote shell | `/usr/bin/ssh` via configuration prompt |

Replace placeholder hosts in the pools. Add explicit machine records when necessary; the commented machine example shows OS, architecture, implementation, frequency, CPUs, scratch directory, and services. Worker attributes must satisfy the run's `DTM_OPSYS`, `DTM_CPUARCH`, and other requested constraints. The regression template uses `Linux_SLES` and `x86_64`; inspect actual detected worker values rather than assuming those labels match your machines.

Arrange noninteractive remote execution, shared installation/source/result paths, and writable worker scratch directories for participating accounts. The old installation prescribed a world-writable `/tmp/dTM`; the code needs usable scratch storage, so choose permissions suitable for your site's user model. On connection refusal the server attempts to start a worker's load daemon through the configured remote shell; repeated failures can disable the worker.

Evidence: [machine monitoring](../../dtm/src/TestMachine.java), [task execution](../../dtm/src/UnitTask.java), [configuration parser](../../dtm/src/dTMConfig.java).

## Verify, start, and inspect

Run verification and startup on the configured server host. Startup enforces the configured administrator account and rejects a ClearCase view environment.

```sh
python3 "$CTI_HOME/dtm/bin/dtm.py" classic -verify
python3 "$CTI_HOME/dtm/bin/dtm.py" classic -start
python3 "$CTI_HOME/dtm/bin/dtm.py" classic -status
python3 "$CTI_HOME/dtm/bin/dtm.py" classic -pool_status Default,Performance
python3 "$CTI_HOME/dtm/bin/dtm.py" classic -dynamic
```

The Python client rejects `-start` if the server is already reachable. Its startup wait loop has a 60-second timeout by default. If startup times out, check server status, both server logs and the Java command configuration before trying again.

After confirming worker readiness, enable a worker with `-enable worker1`. Disable one using `-disable worker1 -info maintenance`. `-cancel 'GROUP:2,5..8'` cancels selected tasks; `-cancel 'GROUP:-1'` cancels a group's tasks. `-stop` stops the service. Use these operations only as part of deliberate pool administration.

## Administer Classic machine pools

Use the **full OpenCTI checkout** on the configured site. [Rebuild the Java classes](#rebuild-server-components) in a staged installation to pick up the Python worker entry point. Old class files can still reference Perl launchers. The [packaged Java dTM target](dtm-native-provider.md) runs one local worker with one to four slots. Its dashboard handles jobs and results. For local worker management, use the [separate managed pool mode](dtm-native-provider.md#administer-a-managed-local-pool). Its private scheduler accepts only the local job protocol. Editing the packaged XML does not turn it into a site scheduler.

The site administrator defines each host's capabilities in a `machine` element in `dTM_conf.xml` and lists its `host` under each desired `pool`. Keep one record per host. The ordinary pools share host capacity. Treat the special `Performance` pool and its reservations separately. A submission requests a pool. Java assigns a compatible machine and starts a worker for each unit. Adding a host to two pools does not double its capacity.

For lasting changes, back up the site XML, update the host lists, check pool references in user defaults and verify the configuration with `-verify`. Schedule a controlled restart after draining active work and reservations. Inspect all affected pools and readiness afterward. Live commands change running state and leave the site XML unchanged.

### Inspect and add

Use the configured administrator account on the private site network. Restrict access to the Classic control socket. Rebuild the server and update the Python client together. Set `DTM_ADMIN_KEY_FILE` in both environments before startup to point to the same private signing key of at least 32 random bytes. Use a mode 0600 file outside worker mounts. Pool, launch-setting and machine changes require the configured administrator account and an HMAC-SHA256 signature. Keep clocks within 30 seconds. The server rejects unsigned clients, including old CGI controls. Other Classic commands still trust the private network. The example assumes an existing pool named `Builders` and a new, provisioned host with the same profile as `worker-a`.

```sh
client="$CTI_HOME/dtm/bin/dtm.py"
site="$CTI_HOME/dtm/conf/dTM_conf.xml"
python3 "$client" classic --config "$site" -pool_status Default,Builders
python3 "$client" classic --config "$site" -addmachine worker-c -pool Builders -sameas worker-a
python3 "$client" classic --config "$site" -machine_status worker-c
```

Check the worker's load service, unit launcher, compiler, scratch and shared paths before using `-enable worker-c`. To add an **existing** host to a second pool, use `-addmachine worker-a -pool Builders -frompool Default` once. The original membership remains. Repeating the same membership is rejected. Use `-createpool NAME` for a new live pool and `-deletepool NAME` only for an empty, unused pool.

The client sends one signed request per host and prints each outcome. A refusal makes the command exit nonzero. A list may partially succeed. Read back membership before retrying.

### Remove one membership or retire a host

Disable with `-disable worker-a -info maintenance`. Wait for active and inactive work to finish. Use `-detachmachine worker-a -pool Builders` to drop only that membership while retaining Default. For retirement use `-rmmachine worker-a` without a pool. Java removes every membership from a stable snapshot. The CLI rejects `-rmmachine` combined with `-pool`. A final membership requires explicit global removal. Performance machines remain reserved for site administration. Recheck each affected pool and reconcile the site XML before restarting.

See the [Python administration client](../../dtm/lib/dtm_admin.py), [Java request handler](../../dtm/src/RequestManager.java), [machine registry](../../dtm/src/TestMachine.java) and [pool membership code](../../dtm/src/Pool.java).

## Submit a Classic campaign

To submit tests, use your configured options file and a new work/log location.

```sh
perl "$CTI_HOME/bin/TM.pl" -d -nomail -f ./local.opt \
  -x DTM_POOL=Default -w "$PWD/distributed.work" \
  -l "$PWD/distributed.log" run
```

`-d=Default:worker1,worker2` restricts submission to specific hosts in that pool. See [running tests](running-tests.md) for results and reproduction artifacts.

## Rebuild server components

The checkout includes Java `.class` files and architecture-specific load monitors; do not assume those binaries suit a new host. An explicit Java rebuild, using a suitable JDK, is:

```sh
javac -d "$CTI_HOME/dtm/lib" "$CTI_HOME"/dtm/src/*.java
```

This replaces class files. No Java build target is supplied by `dtm/src/Makefile`. Test compatibility in the deployment environment before starting the service.

That [Makefile](../../dtm/src/Makefile) builds native `loadd` variants by SSHing to configured build hosts. Its `all` target includes multiple historical architectures. Override the relevant host variable or compile only the desired variant. `copytobindir` maps the lowercase build filenames to runtime names such as `loadd.Linux.x86_64`. Set `BINDIR` explicitly. Launch through `dtm/bin/loadd`. Its [dispatcher](../../dtm/bin/osarch_exec.sh) uses `uname` to select a sibling executable, preserves every argument, and returns the executable's status. Status 127 with a missing-variant message gives the expected path. Status 126 with a permissions message means the variant exists and needs executable permissions. Linux ARM64 requires a build installed as `loadd.Linux.aarch64`. Refresh running load daemons after deploying a rebuild.

For Classic campaigns with a ClearCase view, the [view launcher](../../bin/inview.sh) takes a view tag followed by the command and its arguments. If `CLEARCASE_ROOT` already names the requested view, it runs the command directly. For a different view, set `CTI_CLEARTOOL` in the environment where the launcher runs to select the site's client. By default, the launcher uses `/usr/eclipse/bin/cleartool` if executable, then tries `cleartool` on `PATH`. It uses `/bin/sh` for the command handed to `setview -exec`. [ClearCase setview reference](https://help.hcl-software.com/devops/code/clearcase/11.0.0/oxy_ex-1/com.ibm.rational.clearcase.cc_ref.doc/topics/ct_setview.html)

## Run a Classic performance campaign

For sites using the Classic SSH adapter, the `<rsh>` setting can point to the executable [Python adapter](../../dtm/bin/rsh.py). For existing configurations that name the historical `dtm/bin/rsh.sh`, change that value to the absolute path of `dtm/bin/rsh.py`. Retarget any site symlink to the executable Python adapter. Put Python 3 on the scheduler account's PATH and pass the destination, executable, and each argument separately. The launcher preserves spaces and empty arguments and returns the SSH client's status. Set `CTI_SSH` to a client executable on the scheduler host when the site needs a different client. The default is `ssh` on `PATH`. An executable text client without a shebang runs through `/bin/sh`, including when its name is resolved from PATH. A caller that intentionally needs shell syntax can pass a shell explicitly, such as `sh -c` followed by one script argument.

The [real-hardware application hook](../../Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh) is selected with `APPLICATION_RUN_HOOK`. Set `REAL_HARDWARE_MACHINE` to the Classic dTM host list or host-list file and `REAL_HARDWARE_LOCK_MACHINE` to the worker's timing reference host. When the site has exclusive access and sets `REAL_HARDWARE_DISABLE_LOCKING=TRUE`, give `REAL_HARDWARE_MACHINE` a single hostname. The saved recipe uses `ssh` and `scp` with a Linux target or `remsh` and `rcp` with an HP-UX target. Set `REAL_HARDWARE_REMOTE_SHELL` and `REAL_HARDWARE_COPY` at generation time to select alternate client executables on the compile host. The worker needs its target's timing command and Python 3 for the standalone benchmark limiter. The HP-UX recipe prefers Python 3.9 or newer when available and retains the historical Perl limiter when that runtime is unavailable. The worker needs connectivity to the timing reference host when locking is enabled.

The recipe records the worker and attempt directory in `real_hardware.out`. It copies back `time.out` and the comparator collects per-copy outputs. Classic tests read `compare.results` for output differences and infrastructure failures. A cancellation during lock acquisition waits for the pending request to resolve. The recipe releases a confirmed grant before exiting and skips worker staging.

The recipe removes only a directory it created and releases each acquired lock after its cleanup attempt. It keeps the worker directory after a failed benchmark, a reported core dump, or a collection or comparator failure. When the benchmark fails, the recipe also tries to copy each run's `<unit>.out` and `<unit>.err` under the local `failure-<run-id>/` directory. The worker directory holds the remaining artifacts, including any core files. Set `REAL_HARDWARE_REMOVE_WORK_DIR=FALSE` to retain the worker directory on every run. If a transport failure prevents confirmation that a directory was created or removed, use the logged worker path for inspection. [Isolated verification](../../validation/classic-shell-audit/README.md)

## Rotate dTM server logs

The rebuilt Classic Java scheduler calls `recycle_logs.py` during its 2 a.m. maintenance check. Put Python 3 on the Java service account's `PATH` and deploy the Python files in `dtm/bin` and `dtm/lib` with the rebuilt classes. The scheduler passes its active XML configuration. The recycler prefixes the `log` and `errorlog` names with `dtmhome/log/`, matching the Classic launcher's output redirections.

To run the same maintenance manually, use the scheduler account and pass the same XML file:

```sh
python3 -B "$CTI_HOME/dtm/bin/recycle_logs.py" --config "$CTI_HOME/dtm/conf/dTM_conf.xml"
```

An optional final positive integer overrides the 500,000,000-byte threshold for both logs. An existing log rotates when it exceeds the threshold. Rotation preserves the live file's inode for open writer descriptors and advances the contiguous backup chain through `.6`. The lock serializes Python recyclers of the same log. The Java writer can continue appending during copy and truncate, as with the Classic recycler. The older checked-in Java classes invoke the `recycle_logs.pl` compatibility symlink. That executable resolves to the same Python recycler and reads `DTM_CONF` or the configured Classic environment when no XML path is supplied. The Python `dtm.py classic -start` path performs startup backups, which can have higher generation numbers. [Isolated log maintenance checks](../../validation/dtm-log-maintenance/README.md)

## Check a worker and clean Classic scratch

```sh
python3 "$CTI_HOME/bin/get_load_info.py" --machine worker1 --port 5010
python3 "$CTI_HOME/bin/get_load_info.py" --select-workers -- worker1 worker2
python3 "$CTI_HOME/dtm/bin/cleanup_workdirs.py" --days 30 /srv/dtm/scratch
```

The load check succeeds when CPU idle is above 2%, disk use is below 95%, and swap use is below 90%. The scratch command previews aged entries. Add `--remove` to remove the listed entries, or use `--keep keep.txt` for a list of protected entry names in the scratch directory. A keep list can be a symlink to a regular file. If cleanup cannot read the specified list, it stops before removing entries from that directory. The Classic Java scheduler runs scratch maintenance through this Python command. Use a real directory path and the Classic worker account.

For a Classic host list, use `--select-workers`. Replace calls to the historical `bin/ping_machines.sh` with the host-list command above. It checks TCP `loadd` on port 5010. It prefers an available worker and accepts a valid busy worker as a fallback. If no worker supplies usable measurements, the command prints `ALLDOWN!` and exits with status 1. For a single-host probe, status 0 means available, 1 means busy, and 255 means a connection or measurement failure. H20 readiness uses the scheduler allocation and worker preflight. [Classic shell audit](../audits/classic-shell-audit.md)

The [Classic Python host sweeper](../../bin/CTItmpclean.py) protects directories named `dTM` and their contents at any depth, including explicitly selected roots inside them. Change maintenance commands that name the historical `bin/CTItmpclean.sh` to the Python command below, retaining their existing flags. Retarget site symlinks to the Python executable. Use `-cleandir=DIR` to sweep one scratch directory. The default roots are `/tmp` and `/var/tmp`. A symlink supplied as the cleanup root is skipped.

```sh
python3 "$CTI_HOME/bin/CTItmpclean.py" -dryrun -cutoff=7 "-cleandir=/srv/host scratch"
```

The cutoff compares completed 24-hour periods. With `-cutoff=7`, entries must be at least eight days old. Preview mode lists actions without changing scratch entries or reports. A cleanup reserves its reports and opens `.ctitmpcleanerr` before deleting entries. It publishes `.ctitmpcleanmarker` after successful completion. If report setup fails, the scratch entries are preserved. Use `-xmode` to trace actions. Invalid options or an empty directory value fail before cleanup. The Classic worker cleaner applies its own policy to dedicated dTM work directories.

During scheduler handover, `getlock` retries a failed connection for Classic batch jobs up to five times at three-minute intervals. Once the connection opens, it sends the lock request once.

Install Python 3 on the Classic workers before deploying the rebuilt Java classes and load daemon. Deploy the Python scripts alongside the four historical symlink names used by checked-in Java binaries.

| Old executable name used by shipped Java bytecode | Python target |
| --- | --- |
| `dtm_runUTM.pl` | `dtm_runUTM.py` |
| `dtm_killPS.pl` | `dtm_killPS.py` |
| `cleanup_by_day.pl` | `cleanup_workdirs.py` |
| `recycle_logs.pl` | `recycle_logs.py` |

These are executable aliases. Invoke the Python targets directly for new deployment commands; scripts that explicitly invoke the Perl interpreter must switch to Python. For protected results stored in the native database, use `cleanup_by_day.py` and its preview/apply workflow. The historical scratch alias accepts the Classic directory arguments.

The old `get_sys_info.pl` remains available for shipped load-monitor binaries and unqualified HP-UX, SunOS and Cygwin paths. The rebuilt load-monitor source selects `get_sys_info.py`. Other retired Classic commands use their Python counterparts. See the [retirement record](../audits/perl-entry-retirement.md) for the complete batch.

The Python worker wrappers call the same Classic driver and use the Java task and lock protocols. System information probing supports Linux and macOS. Check site-specific requirements for historical platforms before switching their configured probe. The existing load daemon binaries need rebuilding to pick up the changed embedded probe path.

Use the [native dTM history commands](dtm-native-provider.md#inspect-or-prune-retained-results) for database-backed results on the MacBook. Those commands operate on committed runs and their artifacts.

## Web deployment layout

Serve `www/` as the CTI document root. It contains symlinks to `doc/`, `conf/`, `bin/`, and `dtm/`; `www/index.html` resolves to `doc/index.html`. Configure symlink handling and CGI execution deliberately in the web server. The default configurator's user-home symlink instead points at the repository root, so reconcile that with the `www/` document-root layout rather than assuming it is a complete web deployment.

| URL relative to CTI web root | Purpose |
| --- | --- |
| `index.html` | Documentation landing page |
| `doc/guide/index.html` | Rebuilt static guides |
| `cgi-bin/show-schedule.cgi?sched=...` | Schedule and daily result overview |
| `cgi-bin/show-failures.cgi?sched=...` | Failure details |
| `dtm/www/cgi-bin/dTMState.php` | dTM machine and task display |
| `cgi-bin/start_tests.cgi` | Launch selected configured tests |
| `cgi-bin/addtest.cgi` | Legacy test-import form |

The CGI tools execute commands and modify test/result data under configured accounts. Review account permissions, repository assumptions, and access controls before exposing them. The original Apache 2.2 configuration syntax is not a ready-made configuration for a current server. Static documentation needs no CGI or PHP execution.

To browse configured schedules in React, follow [the Classic schedule export and registration steps](scheduling.md#view-classic-schedules-in-the-react-dashboard). For schedules and performance settings, continue with [scheduling](scheduling.md). For annotations, see [known failures](known-failures.md).

### Open a Classic dTM bookmark in the pilot dashboard

Use this switch only for a dedicated [native dTM pilot](dtm-native-pilot.md#view-and-cancel-pilot-attempts-in-react). Leave `OPENCTI_DTM_PILOT_URL` **unset** on Classic or mixed sites. The pilot supports individual saved tickets. Machine enablement, pool administration and group or user cancellation still require Classic controls.

1. Start the dashboard in the isolated Linux pilot environment with `--state-dir`, `--dtm-pilot-spool` and `--dtm-pilot-port`. Verify that **Run matrix → dTM pilot** shows the expected tickets.
2. Set `OPENCTI_DTM_PILOT_URL` for **both the PHP and CGI processes** on this dedicated deployment. Use the exact dashboard address, for example `http://127.0.0.1:8010/dtm-pilot`. The browser must reach that loopback address. Use the dashboard HTTP port here and keep the Java scheduler port in `--dtm-pilot-port`.
3. Open `dtm/www/cgi-bin/dTMState.php`. It now opens the React ticket list and discards all old parameters. To stop one attempt, find its ticket, choose **Cancel** and confirm. Refresh the page and verify that other tickets remain unchanged.

While the switch is set, `dtm/www/cgi-bin/dtmcmd.cgi` rejects direct requests with HTTP 410. The PHP page rejects old submissions with HTTP 409. An empty or invalid address returns HTTP 503 on the PHP page and keeps Classic commands disabled. Test both paths before reopening the site. Block the retired command path at the web server if the CGI process cannot receive the setting.

To restore Classic, verify the original scheduler and access controls, unset the variable in both environments and reload the services. Keep the pilot spool and collected evidence intact.
