#!/usr/bin/env bash
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Compile the kernels (mm_i8.cc, kmore.cc) the plain llvm-aie (Peano) way with one or more llvm-aie installs and
# compare the code: per function bundles, MACs, accumulator and operand stack traffic (lstcount.py).
#
# usage: build.sh <llvm-aie dir> [<llvm-aie dir> ...]
#   e.g. build.sh /path/llvm-aie-nightly /path/llvm-aie-patched
# Needs XILINX_VITIS (the AIE API headers: $XILINX_VITIS/aietools/include). Output: ./out/<n>_<kernel>.o and
# ./out/<n>.lst (both kernels' listings), or $MMCORE_OUT.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -ge 1 ] || { sed -n 5,11p "$0"; exit 2; }
[ -n "${XILINX_VITIS:-}" ] || { echo "build.sh: XILINX_VITIS is not set (AIE API headers)" >&2; exit 2; }
out="${MMCORE_OUT:-$PWD/out}"
mkdir -p "$out"

lists=()
n=0
for llvm in "$@"; do
    [ -x "$llvm/bin/clang++" ] || { echo "build.sh: no $llvm/bin/clang++" >&2; exit 2; }
    n=$((n + 1))
    : > "$out/$n.lst"
    for src in mm_i8 kmore; do
        obj="$out/${n}_$src.o"
        "$llvm/bin/clang++" -O2 -std=c++20 --target=aie2ps-none-unknown-elf -DNDEBUG \
            -Wno-explicit-specialization-storage-class -I"$XILINX_VITIS/aietools/include" \
            -c "$here/$src.cc" -o "$obj"
        "$llvm/bin/llvm-objdump" -d --no-show-raw-insn "$obj" >> "$out/$n.lst"
    done
    echo "[$n] $llvm: $("$llvm/bin/clang++" --version | head -1)"
    lists+=("$out/$n.lst")
done
python3 "$here/lstcount.py" "${lists[@]}"
