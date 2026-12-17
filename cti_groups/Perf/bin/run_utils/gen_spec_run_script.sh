#!/bin/sh
# Emit the standalone local run and comparison recipe used by Makefile.perf.

fail() {
    printf '%s: %s\n' "$0" "$*" >&2
    exit 1
}

dataset() {
    case "$1" in
        test|train|ref) ;;
        *) fail "Invalid input or output dataset: $1" ;;
    esac
}

input=${SPECIN:-ref}
output=${SPECOUT:-$input}
dataset "$input"
dataset "$output"

source=${UNITSRCPATH:-}
source=${source%/}
case "$source" in
    /*/Src) ;;
    *) fail "UNITSRCPATH must name the unit's absolute Src directory" ;;
esac
unit_dir=${source%/*}
unit=${unit_dir##*/}
group_dir=${unit_dir%/*}
group=${group_dir##*/}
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
run_script=$source/bin/run_utils/run_${group}_$input
diff_script=$source/bin/run_utils/diff_${group}_$output
[ -x "$run_script" ] || fail "Cannot execute run helper: $run_script"
[ -x "$diff_script" ] || fail "Cannot execute comparison helper: $diff_script"

setting() {
    printf "%s='" "$1"
    value=$2
    while [ "${value#*\'}" != "$value" ]; do
        printf "%s'\\\\''" "${value%%\'*}"
        value=${value#*\'}
    done
    printf "%s'\n" "$value"
}

printf '#!/bin/sh\n'
setting input "$input"
setting unit "$unit"
setting executable "$executable"
setting run_script "$run_script"
setting diff_script "$diff_script"
setting unit_dir "$unit_dir"
cat <<'RECIPE'

fail() {
    printf '%s: %s\n' "$0" "$*" >&2
    exit 1
}

if [ -L ./compare.results ] || { [ -e ./compare.results ] && { [ ! -f ./compare.results ] || [ -s ./compare.results ]; }; }; then
    fail "Use a fresh workspace to keep the existing comparison evidence"
fi
mkdir ./run || fail "Use a fresh workspace to keep the existing run directory"

stage_inputs() {
    for file in "$1"/*; do
        if [ -e "$file" ] || [ -L "$file" ]; then
            cp -R "$file" ./run/ || fail "Cannot stage $file"
        fi
    done
}

[ -d "./data/$input/input" ] || fail "Missing input dataset: $input"
stage_inputs ./data/all/input
stage_inputs "./data/$input/input"
cp "./$executable" ./run/ || fail "Cannot stage $executable"

# A benchmark failure keeps its output and bypasses comparison.
(cd ./run && "$run_script" "$unit" "${SIMULATOR:-none}") || exit "$?"
exec "$diff_script" "$unit" "$PWD/run" "$unit_dir"
RECIPE
