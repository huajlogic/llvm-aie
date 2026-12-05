# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Per-function counts of an aie2ps `llvm-objdump -d` listing: bundles, MAC instructions, and the
stack traffic: accumulator halves (bm*) and operand vectors (x*) stored to / loaded from [sp].

usage: lstcount.py <listing> [<listing> ...]
"""
import re
import sys


def count(path):
    funcs = {}
    cur = None
    for line in open(path):
        m = re.match(r"^[0-9a-f]+ <([A-Za-z_][\w]*)>:$", line)
        if m:
            cur = funcs.setdefault(m.group(1), {"bundles": 0, "vmac": 0, "acc_st": 0, "acc_ld": 0, "vec_st": 0, "vec_ld": 0})
            continue
        if cur is None or not re.match(r"^\s+[0-9a-f]+:\s", line):
            continue
        cur["bundles"] += 1
        cur["vmac"] += len(re.findall(r"\bvm(?:ac|ul)(?:\.f)?\s+[dc]m", line))
        # accumulator halves (bm*) vs operand vectors (x*) moved to / from the stack
        cur["acc_st"] += len(re.findall(r"\bvst\s+bm\w+, \[sp", line))
        cur["acc_ld"] += len(re.findall(r"\bvld[ab]?\s+bm\w+, \[sp", line))
        cur["vec_st"] += len(re.findall(r"\bvst\s+x\d+, \[sp", line))
        cur["vec_ld"] += len(re.findall(r"\bvld[ab]?\s+x\d+, \[sp", line))
    return funcs


def main():
    for path in sys.argv[1:]:
        print(path)
        for name, c in count(path).items():
            print(f"  {name:20s} bundles {c['bundles']:4d}  MAC instr {c['vmac']:4d}  "
                  f"acc spill st/ld {c['acc_st']:3d}/{c['acc_ld']:<3d}  operand spill st/ld {c['vec_st']:3d}/{c['vec_ld']:<3d}")


if __name__ == "__main__":
    main()
