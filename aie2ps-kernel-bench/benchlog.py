# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Read the board log of mmcore_bench.cc / kbench.cc runs and print one table: per kernel the core cycles of
each call (CYCn), whether its checksum (SUMn) matched the host's expected value, and the MAC-instruction
efficiency where it means something. Only the klog block after the LAST "[netboot] run" line counts (a
netload console can start with the previous run's tail).

usage: benchlog.py [--expect] <label>=<board log> [<label>=<board log> ...]
  --expect: also a test. A label "nightly" or "patched" is compared with expected.json "board"; every kernel must
  give exactly its expected cycles, checksum ok and GOLDEN PASS. Exit 1 on any mismatch.
"""
import json
import os
import re
import sys

# kernel names and MAC instructions per call (one MAC instruction per cycle at peak), by bench
BENCH = {
    "mmcore": (["mm_i8_2x2", "mm_i8_2x4", "mm_i8_2x4_unrolled"], [768, 768, 768]),
    "kbench": (["gemm_i16", "gemm_bf16", "fir_i16", "ew_i8"], [384, 192, None, None]),
}


def parse(path):
    text = open(path, errors="ignore").read()
    i = text.rfind("[netboot] run")
    block = text[i:] if i >= 0 else text
    cyc, sums = {}, {}
    for m in re.finditer(r"\]\s*CYC(\d)\s*=\s*(-?\d+)", block):
        cyc.setdefault(int(m.group(1)), []).append(int(m.group(2)))
    for m in re.finditer(r"\]\s*SUM(\d)\s*=\s*(-?\d+)", block):
        sums[int(m.group(1))] = int(m.group(2))
    want = {}
    m = re.search(r"expected SUM0 = SUM1 = SUM2 = (-?\d+)", block)
    if m:
        want = {k: int(m.group(1)) for k in range(3)}
    for m in re.finditer(r"expected SUM(\d) = (-?\d+)", block):
        want[int(m.group(1))] = int(m.group(2))
    bench = "kbench" if "[kbench]" in block else "mmcore"
    golden = "PASS" if "GOLDEN PASS" in block else ("FAIL" if "GOLDEN FAIL" in block else "?")
    return bench, cyc, sums, want, golden


def main():
    args = sys.argv[1:]
    check = "--expect" in args
    args = [a for a in args if a != "--expect"]
    exp = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "expected.json")))["board"]
    rows, fails = [], []
    for arg in args:
        label, path = arg.split("=", 1)
        bench, cyc, sums, want, golden = parse(path)
        names, macs = BENCH[bench]
        for k, name in enumerate(names):
            c = cyc.get(k, [])
            if not c:
                continue
            ok = "ok" if k in sums and sums.get(k) == want.get(k) else "BAD"
            eff = f"{100.0 * macs[k] / min(c):5.1f} %" if macs[k] else "    -"
            spread = f"{min(c)}" if min(c) == max(c) else f"{min(c)}-{max(c)}"
            rows.append((name, label, spread, eff, ok, golden))
            cyc_want = exp.get(label, {}).get(name)
            if check and (ok != "ok" or golden != "PASS" or (cyc_want is not None and max(c) != cyc_want)):
                fails.append(f"{name} {label}: cycles {spread} (expected {cyc_want}), SUM {ok}, GOLDEN {golden}")
    print(f"{'kernel':20s} {'compiler':12s} {'cycles/call':>12s} {'MAC eff':>8s}  SUM  GOLDEN")
    for r in sorted(rows, key=lambda r: (r[0], r[1])):
        print(f"{r[0]:20s} {r[1]:12s} {r[2]:>12s} {r[3]:>8s}  {r[4]:3s}  {r[5]}")
    if check:
        for f in fails:
            print("FAIL", f)
        print(f"benchlog: {'PASS' if not fails and rows else 'FAIL'}")
        return 1 if fails or not rows else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
