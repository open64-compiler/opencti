#!/usr/bin/env bash
set -euo pipefail

rm -f compare.results
TIMEFORMAT='compile_wall_seconds=%3R'
{ time "$NVCC" -std=c++11 -arch=sm_90 --fmad=false gemm_driver.cu selected.cu -o gemm_driver 2>&3; } 3>&2 2>&1
TIMEFORMAT='execution_wall_seconds=%3R'
{ time ./gemm_driver > gemm.stdout 2>&3; } 3>&2 2>&1
cat gemm.stdout
actual=$(sed -n 's/.*C\[0,0\]=//p' gemm.stdout)
expected=$(cat oracle.txt)
if [[ $actual != "$expected" ]]; then
    printf 'C[0,0]: got %s, expected %s\n' "$actual" "$expected" | tee compare.results
    exit 1
fi
: > compare.results
