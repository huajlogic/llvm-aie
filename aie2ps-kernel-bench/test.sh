#!/usr/bin/env bash
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Static regression test of the seven one-core kernels (no board): compile mm_i8.cc and kmore.cc with the patched
# llvm-aie, check every kernel's counts against expected.json and, when the nightly is given too, that no kernel
# got longer than with the nightly.
#
# usage: test.sh <llvm-aie with 0001-0003> [<llvm-aie nightly>]
# Needs XILINX_VITIS (AIE API headers). Exit 0 = PASS.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -ge 1 ] || { sed -n 5,10p "$0"; exit 2; }
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
MMCORE_OUT="$out" bash "$here/build.sh" "$@" > "$out/build.log" || { cat "$out/build.log"; exit 2; }
rc=0
if [ $# -ge 2 ]; then
    python3 "$here/check_static.py" "$out/2.lst" --expect nightly || rc=1
    python3 "$here/check_static.py" "$out/1.lst" --expect patched --not-worse-than "$out/2.lst" || rc=1
else
    python3 "$here/check_static.py" "$out/1.lst" --expect patched || rc=1
fi
echo "test.sh: $([ $rc = 0 ] && echo PASS || echo FAIL)"
exit $rc
