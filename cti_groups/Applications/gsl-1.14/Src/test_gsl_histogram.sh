#! /bin/sh

work=$(mktemp -d ./gsl-histogram-check.XXXXXX) || exit 1

fail() {
    printf 'gsl-histogram check: %s. Evidence: %s\n' "$1" "$work" >&2
    exit 1
}

trap 'fail "Interrupted"' HUP INT TERM

cat > "$work/expected.out" <<EOF || fail "Cannot save the expected output"
1 2 1
2 3 2
3 4 0
4 5 1
EOF

printf '%s\n' '1 2 2.5 4' > "$work/input" || fail "Cannot save the input"
status=0
./gsl-histogram 1 5 4 < "$work/input" > "$work/raw.out" 2> "$work/stderr" || status=$?
[ "$status" -eq 0 ] || fail "Program exited with status $status"
tr -d '\r' < "$work/raw.out" > "$work/actual.out" || fail "Cannot normalize output"
cmp "$work/expected.out" "$work/actual.out" || fail "Output differs from the expected histogram"
rm -r "$work"
