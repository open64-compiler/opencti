#!/bin/sh
# ====================================================================
#
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# All Rights Reserved.
#
# Open64 is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# Open64 is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.
#
# ====================================================================
# APPLICATION_RUN_HOOK receives the unit and the destination for its saved recipe.
if [ "$#" -ne 2 ] || [ -z "$2" ]; then
  printf 'Usage: %s group/unit run-hook-file\n' "$0" >&2
  exit 2
fi

unit=${1##*/}
group=${1%/*}
group=${group##*/}
hook=$2

shell_quote() {
  value=$1
  printf "'"
  while [ "${value#*\'}" != "$value" ]; do
    printf "%s'\\\\''" "${value%%\'*}"
    value=${value#*\'}
  done
  printf "%s'" "$value"
}

setting() {
  printf '%s=' "$1"
  shell_quote "$2"
  printf '\n'
}

error() {
  printf 'Classic real-hardware recipe: %s\n' "$1" >&2
  {
    printf '#!/bin/sh\n'
    setting result_file "./$unit.result"
    printf 'printf "bad\\n" > compare.results\n'
    printf 'printf "DriverInternalError\\n" > "$result_file"\nexit 1\n'
  } > "$hook" && chmod +x "$hook"
  exit 1
}

for name in "$unit" "$group" "${REAL_HARDWARE_INPUT:-}"; do
  case "$name" in
    ''|.|..|-*|*[!a-zA-Z0-9_.-]*) error "Invalid unit, group, or input name: $name" ;;
  esac
done
[ -n "${CTI_HOME:-}" ] || error "CTI_HOME is required"
[ -n "${CTI_GROUPS:-}" ] || error "CTI_GROUPS is required"
[ -n "${REAL_HARDWARE_MACHINE:-}" ] || error "REAL_HARDWARE_MACHINE is required"

case "${REAL_HARDWARE_DISABLE_LOCKING:-FALSE}" in
  true|TRUE) locking=false ;;
  *)
    locking=true
    [ -n "${DTM_HOME_DIR:-}" ] || error "DTM_HOME_DIR is required when locking"
    [ -n "${REAL_HARDWARE_LOCK_MACHINE:-}" ] || error "REAL_HARDWARE_LOCK_MACHINE is required when locking"
    ;;
esac

case "${CTI_TARGET_OS:-}" in
  Linux) default_shell=ssh; default_copy=scp ;;
  HP-UX) default_shell=remsh; default_copy=rcp ;;
  *) error "Unsupported CTI_TARGET_OS: ${CTI_TARGET_OS:-unset}" ;;
esac

minutes=${REAL_HARDWARE_TIME_LIMIT:-30}
case "$minutes" in
  0|[1-9]*) case "$minutes" in *[!0-9]*) error "Invalid time limit: $minutes" ;; esac ;;
  *) error "Invalid time limit: $minutes" ;;
esac
limit=$((minutes * 60))

case "$group" in
  SPECint2000) group=CINT99 ;;
  SPECint99_rejects) group=CINT99_rejects ;;
  SPECfp2000) group=CFP99 ;;
  SPECint2006) group=CINT06 ;;
  SPECfp2006) group=CFP06 ;;
  SPEC2006_rejects) group=C06_rejects ;;
esac

executable=${unit##*.}
executable=${executable%_m}
executable=${executable%_s}
case "$unit" in
  166.ssim) executable=ssimbench ;;
  176.gcc) executable=cc1 ;;
  469.xercescbmk) executable=xercesc_exe ;;
  482.sphinx3) executable=sphinx_livepretend ;;
  483.xalancbmk) executable=Xalan ;;
  nas_kernels) executable=check10k ;;
  grep) executable=gnugrep ;;
  impact) executable=Lopti ;;
  gnuchess_5.07) executable=gnuchess ;;
esac

{
  printf '#!/bin/sh\n'
  setting unit "$unit"
  setting executable "$executable"
  setting input "$REAL_HARDWARE_INPUT"
  setting target_os "$CTI_TARGET_OS"
  setting lock_key "$REAL_HARDWARE_MACHINE"
  setting clock_host "${REAL_HARDWARE_LOCK_MACHINE:-}"
  setting locking "$locking"
  setting dtm_home "${DTM_HOME_DIR:-}"
  setting transport "${REAL_HARDWARE_REMOTE_SHELL:-$default_shell}"
  setting copy "${REAL_HARDWARE_COPY:-$default_copy}"
  setting run_benchmark "${REAL_HARDWARE_RUN_BENCHMARK:-TRUE}"
  setting remove_work "${REAL_HARDWARE_REMOVE_WORK_DIR:-TRUE}"
  setting limit "$limit"
  setting library_path "${LD_LIBRARY_PATH:-}"
  setting remote_env "${REMOTE_ENV:-}"
  setting bindings "${PERF_BIND_CMDS:-}"
  setting run_tool "run_${group}_perf_${REAL_HARDWARE_INPUT}"
  setting diff_tool "diff_${group}_perf_${REAL_HARDWARE_INPUT}"
  setting tools_dir "$CTI_GROUPS/Perf/bin/run_utils"
  setting limiter "$CTI_HOME/Scripts/real_hardware_scripts/dan_limit.py"
  setting legacy_limiter "$CTI_HOME/Scripts/real_hardware_scripts/dan_limit.pl"

  # Function definition and recipe are embedded for standalone Classic replay.
  cat <<'RECIPE'

shell_quote() {
  value=$1
  printf "'"
  while [ "${value#*\'}" != "$value" ]; do
    printf "%s'\\\\''" "${value%%\'*}"
    value=${value#*\'}
  done
  printf "%s'" "$value"
}

valid_host() {
  case "$1" in
    ''|-*|*[!a-zA-Z0-9_.-]*) return 1 ;;
  esac
}

remote() {
  line=
  for word do
    line="$line $(shell_quote "$word")"
  done
  if [ "$target_os" = HP-UX ]; then
    "$transport" "$machine" -n "$line"
  else
    "$transport" -n -- "$machine" "$line"
  fi
}

log=real_hardware.out
compare=$PWD/compare.results
: > "$log" || exit 1
: > "$compare" || exit 1
locked=false
owned=false
retain_worker=false
cancel_status=0

record() {
  printf '%s\n' "$*" >> "$log"
}

fail() {
  record "$*"
  printf '%s\n' "$*" >> "$compare"
  exit 1
}

checked() {
  "$@" >> "$log" 2>&1 || fail "Failed to $*"
}

finish() {
  status=$?
  trap - 0
  trap '' HUP INT TERM
  if [ "$owned" = true ]; then
    case "$remove_work:$retain_worker" in
      TRUE:false|true:false)
        if ! remote /bin/rm -rf "$remote_dir" >> "$log" 2>&1; then
          record "Worker cleanup failed for $machine:$remote_dir"
          status=1
        fi ;;
      *) record "Worker directory retained at $machine:$remote_dir" ;;
    esac
  fi
  if [ "$locked" = true ]; then
    if ! "$dtm_home/bin/releaselock" "$machine" >> "$log" 2>&1; then
      record "Lock release failed for $machine"
      status=1
    fi
  fi
  if [ "$status" -ne 0 ]; then
    printf 'Real-hardware recipe exited with status %s. See %s.\n' "$status" "$log" >> "$compare"
  fi
  exit "$status"
}

defer_cancellation() {
  trap 'cancel_status=129' HUP
  trap 'cancel_status=130' INT
  trap 'cancel_status=143' TERM
}

honor_cancellation() {
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  [ "$cancel_status" -eq 0 ] || exit "$cancel_status"
}

trap finish 0
honor_cancellation

copies=${PERF_NUM_COPIES:-1}
case "$copies" in
  ''|0*|*[!0-9]*) fail "PERF_NUM_COPIES must be a positive integer" ;;
esac

case "${REAL_HARDWARE_VERIFY_TESTANDTRAIN:-FALSE}" in
  TRUE|true)
    for size in test train; do
      record "Starting $size run ..."
      checked rm -rf ./run
      : > "$compare" || exit 1
      checked "./$unit.runvanilla.sh" "SPECIN=$size" "SPECOUT=$size"
    done ;;
esac

record "Starting ref run ..."
checked rm -rf ./run
: > "$compare" || exit 1
checked rm -f ./time.out

stamp=$(date '+%Y%m%d%H%M%S') || fail "Cannot generate the worker directory name"
run_id=opencti-$unit-$stamp-$$
remote_dir=/tmp/$run_id
if [ "$locking" = true ]; then
  valid_host "$clock_host" || fail "Invalid lock-clock host: $clock_host"
  # Finish receiving an in-flight grant even if the caller signals the whole
  # process group. Register ownership before acting on a deferred cancellation.
  defer_cancellation
  grant_status=0
  machine=$(
    trap '' HUP INT TERM
    exec "$dtm_home/bin/getlock" "$lock_key" "-info=$run_id" "-waittime=${TIME_LIMIT:-0}" 2>> "$log"
  ) || grant_status=$?
  if [ "$grant_status" -eq 0 ] && valid_host "$machine"; then
    locked=true
  fi
  honor_cancellation
  [ "$grant_status" -eq 0 ] || fail "Cannot acquire a Classic dTM lock for $lock_key"
  [ "$locked" = true ] || fail "Classic dTM returned an invalid worker name"
else
  machine=$lock_key
  valid_host "$machine" || fail "Lock bypass requires a single worker hostname"
fi

destination=$machine:$remote_dir
record "Running on $destination"
# A collision or an unacknowledged mkdir must never authorize removal.
checked remote /bin/mkdir -m 700 "$remote_dir"
owned=true

checked "$copy" "$tools_dir/$run_tool" "./$executable" "$destination/"
checked "$copy" "$limiter" "$destination/"
if [ "$target_os" = HP-UX ]; then
  checked "$copy" "$legacy_limiter" "$destination/"
fi

# Put each glob match in its own copy argument, including filenames with spaces.
copy_inputs() {
  target=$1
  shift
  if [ ! -e "$1" ] && [ ! -L "$1" ]; then
    return
  fi
  checked "$copy" -r "$@" "$target/"
}

if [ -d ./input.gz.ref ]; then
  checked cp ./input.gz.ref/*input.gz .
  checked gunzip -f ./*input.gz
fi
if [ -d ./output.gz.ref ]; then
  checked cp ./output.gz.ref/*out*.ref.gz .
  checked gunzip -f ./*.out*.ref.gz
fi

i=0
while [ "$i" -lt "$copies" ]; do
  worker_run=$remote_dir/run$i
  checked remote /bin/mkdir "$worker_run"
  copy_inputs "$machine:$worker_run" "./data/$input/input/"*
  copy_inputs "$machine:$worker_run" ./data/all/input/*
  copy_inputs "$machine:$worker_run" ./input.ref/*
  copy_inputs "$machine:$worker_run" ./output.ref/*
  [ ! -f ./rscript.sh ] || checked "$copy" ./rscript.sh "$machine:$worker_run/"
  [ ! -d ./input.gz.ref ] || copy_inputs "$machine:$worker_run" ./*.input
  [ ! -d ./output.gz.ref ] || copy_inputs "$machine:$worker_run" ./*.out*.ref
  checked remote /bin/ln -s "../$executable" "$worker_run/$executable"
  i=$((i + 1))
done

write_command() {
  printf '#!/bin/sh\n'
  if [ "${PERF_BIND_PROC:-FALSE}" = TRUE ] && [ -n "$bindings" ]; then
    # Existing Classic options store escaped quotes around each BIND value.
    printf 'export '
    printf '%s\n' "$bindings" | sed 's/\\"/"/g'
  fi
  printf "pids=\n"
  i=0
  while [ "$i" -lt "$copies" ]; do
    if [ "${PERF_BIND_PROC:-FALSE}" = TRUE ]; then
      printf '$BIND%s ' "$i"
    fi
    printf './%s %s none run%s &\npids="$pids $!"\n' "$run_tool" "$unit" "$i"
    i=$((i + 1))
  done
  cat <<'WAIT'
status=0
for pid in $pids; do
  wait "$pid" || status=$?
done
exit "$status"
WAIT
}

write_remote_run() {
  printf '#!/bin/sh\numask 002\nexport TZ=PST8PDT\nexport LD_LIBRARY_PATH='
  shell_quote "$library_path"
  printf '\n'
  if [ -n "$remote_env" ]; then
    # REMOTE_ENV is a trusted Classic option whose assignments use ^ separators.
    printf 'export '
    printf '%s\n' "$remote_env" | tr '^' ' '
  fi
  if [ "$locking" = false ]; then
    printf 'clock() { date; }\n'
  elif [ "$target_os" = HP-UX ]; then
    printf 'clock() { remsh %s -n /bin/date; }\n' "$clock_host"
  else
    printf 'clock() { ssh -n -- %s /bin/date; }\n' "$clock_host"
  fi
  printf 'clock > time.out 2>&1\n'
  if [ "$target_os" = HP-UX ]; then
    printf 'if python3 -c "import sys; sys.exit(sys.version_info < (3,9))" >/dev/null 2>&1; then\n'
    printf '  ./dan_limit.py %s /bin/time ./command.sh >> time.out 2>&1\n' "$limit"
    printf 'else\n  ./dan_limit.pl %s /bin/time ./command.sh >> time.out 2>&1\nfi\n' "$limit"
  else
    printf "./dan_limit.py %s /usr/bin/time -f '%s' ./command.sh >> time.out 2>&1\n" \
      "$limit" 'real %E\nuser %U\nsys  %S'
  fi
  printf 'status=$?\nclock >> time.out 2>&1\nexit "$status"\n'
}

write_command > command.sh || fail "Cannot write command.sh"
write_remote_run > remote-run.sh || fail "Cannot write remote-run.sh"
checked "$copy" ./command.sh ./remote-run.sh "$destination/"
checked remote /bin/chmod u+x "$remote_dir/$run_tool" "$remote_dir/$executable" \
  "$remote_dir/command.sh" "$remote_dir/remote-run.sh" "$remote_dir/${limiter##*/}"
if [ "$target_os" = HP-UX ]; then
  checked remote /bin/chmod u+x "$remote_dir/${legacy_limiter##*/}"
fi

collect_failure_logs() {
  diagnostics=./failure-$run_id
  if ! mkdir -m 700 "$diagnostics" >> "$log" 2>&1; then
    record "Cannot create local failure log directory: $diagnostics"
    return
  fi
  record "Collecting per-copy failure logs under $diagnostics"
  i=0
  while [ "$i" -lt "$copies" ]; do
    local_run=$diagnostics/run$i
    if mkdir "$local_run" >> "$log" 2>&1; then
      for suffix in out err; do
        source=$destination/run$i/$unit.$suffix
        "$copy" "$source" "$local_run/" >> "$log" 2>&1 ||
          record "Could not collect $source"
      done
    fi
    i=$((i + 1))
  done
}

case "$run_benchmark" in
  TRUE|true)
    run_status=0
    remote /bin/sh -c 'cd "$1" && exec ./remote-run.sh' sh "$remote_dir" >> "$log" 2>&1 || run_status=$?
    if [ "$run_status" -ne 0 ]; then
      retain_worker=true
    fi
    timing_collected=true
    if ! "$copy" "$destination/time.out" ./time.out >> "$log" 2>&1; then
      timing_collected=false
      retain_worker=true
    elif grep -Eiq 'coredump|core dumped' ./time.out; then
      retain_worker=true
    fi
    if [ "$run_status" -ne 0 ]; then
      [ "$timing_collected" = true ] || record "Cannot collect time.out from $destination"
      collect_failure_logs
      fail "Worker benchmark exited with status $run_status"
    fi
    [ "$timing_collected" = true ] || fail "Cannot collect time.out from $destination"
    ;;
esac

[ -x "$tools_dir/$diff_tool" ] || fail "Cannot execute comparator: $tools_dir/$diff_tool"
i=0
while [ "$i" -lt "$copies" ]; do
  if ! "$tools_dir/$diff_tool" "$unit" "$destination/run$i" "run$i" "$compare" "$copy" >> "$log" 2>&1; then
    retain_worker=true
    fail "Cannot collect or compare worker output for copy $i at $destination/run$i"
  fi
  i=$((i + 1))
done
exit 0
RECIPE
} > "$hook" || exit 1
chmod +x "$hook"
