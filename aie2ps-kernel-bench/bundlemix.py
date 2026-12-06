# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Where do a kernel's bundles go? For one function of an aie2ps `llvm-objdump -d` listing (build.sh's out/N.lst):

* every bundle in one class: MAC (holds a vmac/vmul), nop only, stack move without a MAC, other without a MAC;
  "MAC" bundles cost no extra cycle for whatever else they carry, the other three classes do;
* accumulator (bm*) and operand (x*) stack stores / loads, split into "hidden" (in a MAC bundle) and "exposed";
* the MAC destination registers and how many MACs write a register other than their accumulator input (a chain
  moving between registers).

usage: bundlemix.py <function> <listing> [<listing> ...]
"""
import collections
import re
import sys

MAC = ("vmac", "vmul", "vmac.f", "vmul.f")


def bundles(path, fn):
    out, on = [], False
    for line in open(path):
        m = re.match(r"^[0-9a-f]+ <([\w.]+)>:$", line)
        if m:
            on = m.group(1) == fn
            continue
        if on and re.match(r"^\s+[0-9a-f]+:\s", line):
            body = line.split(":", 1)[1].split("//")[0]
            out.append([s.split(None, 1) for s in body.split(";") if s.strip()])
    return out


def analyse(path, fn):
    cls, mv, dst = collections.Counter(), collections.Counter(), collections.Counter()
    moved = macs = 0
    for b in bundles(path, fn):
        ops = [s[0] for s in b]
        has_mac = any(o in MAC for o in ops)
        stack = False
        for s in b:
            if len(s) > 1 and "[sp" in s[1] and s[0] in ("vst", "vlda", "vldb", "vld"):
                stack = True
                reg = s[1].split(",")[0].strip()
                kind = "acc" if reg.startswith(("bm", "cm", "dm")) else "operand"
                mv[(kind, "st" if s[0] == "vst" else "ld", "hidden" if has_mac else "exposed")] += 1
            if s[0] in MAC:
                regs = [r.strip() for r in s[1].split(",")]
                macs += 1
                dst[regs[0]] += 1
                if s[0].startswith("vmac") and regs[0] != regs[1]:
                    moved += 1
        if has_mac:
            cls["MAC"] += 1
        elif all(o.startswith("nop") for o in ops):
            cls["nop only"] += 1
        elif stack:
            cls["stack move, no MAC"] += 1
        else:
            cls["other, no MAC"] += 1
    return cls, mv, dst, moved, macs


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    fn = sys.argv[1]
    for path in sys.argv[2:]:
        cls, mv, dst, moved, macs = analyse(path, fn)
        print(f"{path}: {fn}, {sum(cls.values())} bundles")
        print("  bundles: " + ", ".join(f"{k} {cls[k]}" for k in ("MAC", "nop only", "stack move, no MAC", "other, no MAC")))
        for kind in ("acc", "operand"):
            st = [mv[(kind, "st", h)] for h in ("hidden", "exposed")]
            ld = [mv[(kind, "ld", h)] for h in ("hidden", "exposed")]
            print(f"  {kind:7s} stack st {sum(st):3d} ({st[0]} hidden, {st[1]} exposed), "
                  f"ld {sum(ld):3d} ({ld[0]} hidden, {ld[1]} exposed)")
        print(f"  MACs {macs}, of which a chain moving register {moved}; destinations "
              + " ".join(f"{r}:{n}" for r, n in sorted(dst.items())))


if __name__ == "__main__":
    main()
