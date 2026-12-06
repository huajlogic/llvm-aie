# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Static regression check of the seven one-core kernels (no board).

Compares the per-kernel counts of a listing (lstcount.py: bundles, MAC instructions, accumulator and operand
stack traffic) with expected.json, and optionally checks that no kernel has more bundles than with another
compiler (the "no loss" rule; stack traffic alone is not a loss: gemm_bf16 moves more accumulators through the
stack with the patches and is still 136 bundles shorter).

usage: check_static.py <listing> [--expect nightly|patched] [--not-worse-than <listing>]
exit 0 = PASS, 1 = a count differs / a kernel is longer, 2 = usage / missing kernel
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lstcount import count  # noqa: E402

FIELDS = ["bundles", "vmac", "acc_st", "acc_ld", "vec_st", "vec_ld"]
LABELS = ["bundles", "MAC instr", "acc st", "acc ld", "operand st", "operand ld"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("listing")
    ap.add_argument("--expect", default="patched", help="column of expected.json 'static' (nightly | patched)")
    ap.add_argument("--not-worse-than", metavar="LISTING", help="fail if a kernel has more bundles than here")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    want = json.load(open(os.path.join(here, "expected.json")))["static"][a.expect]
    got = count(a.listing)
    base = count(a.not_worse_than) if a.not_worse_than else None
    fails = 0
    for name, exp in want.items():
        if name not in got:
            print(f"FAIL {name}: not in {a.listing}")
            return 2
        cur = [got[name][f] for f in FIELDS]
        diffs = [f"{l} {c} (expected {e})" for l, c, e in zip(LABELS, cur, exp) if c != e]
        line = "ok  " if not diffs else "FAIL"
        msg = "; ".join(diffs) if diffs else f"bundles {cur[0]}, MAC instr {cur[1]}"
        if base is not None:
            b = base[name]["bundles"]
            if cur[0] > b:
                line, msg = "FAIL", msg + f"; {cur[0]} bundles > {b} of the reference compiler"
            else:
                msg += f" (reference {b})"
        fails += line == "FAIL"
        print(f"{line} {name:20s} {msg}")
    print(f"check_static: {'PASS' if not fails else f'FAIL ({fails} kernel(s))'} against '{a.expect}'")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
