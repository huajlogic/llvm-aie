# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Performance table of an mlir-aie bench run (the MLAIE lines mlaie_host.cc prints).

Per kernel and compiler label: core cycles per call, MAC efficiency (MAC instructions / cycles; 100 % = one MAC
every cycle), whether every call took the same count, and the checksum against the one the aiehlc board benches
verified (GOLDEN PASS, same inputs). With the aiehlc numbers of expected.json beside it for the labels nightly /
patched.

With --expect, also the cycles of the last call against expected.json "board_mlaie" (the board test: a one-core
kernel with resident operands gives the same count on every run).

usage: mlaie_report.py <board.log> [--markdown] [--expect]
exit 0 = every run completed with the expected checksum (and cycles), 1 = not, 2 = no MLAIE lines
"""
import argparse
import json
import os
import re
import sys

# Checksums of the board benches' GOLDEN-PASS runs (mmcore_bench SUMn, kbench SUMn): the outputs are exact, so
# every compiler must give these.
SUMS = {
    "mm_i8_2x2": -1095774, "mm_i8_2x4": -1095774, "mm_i8_2x4_unrolled": -1095774,
    "gemm_i16": -29628246, "gemm_bf16": -381665280, "fir_i16": 1193209000, "ew_i8": 302884797,
}
# MAC instructions per call (the MAC-efficiency numerator); fir / ew are not MAC-bound.
MACS = {"mm_i8_2x2": 768, "mm_i8_2x4": 768, "mm_i8_2x4_unrolled": 768, "gemm_i16": 384, "gemm_bf16": 192}
LINE = re.compile(r"MLAIE (\S+) (\S+) rc=(-?\d+) done=0x([0-9a-fA-F]+) CYC ([-\d ]+) SUM (-?\d+)")


def parse(path):
    """MLAIE lines -> {(label, kernel): run}. A console that interleaves two copies of the output can splice
    lines into a bogus label ("patnightly"): a label seen with fewer kernels than the most complete one is dropped
    and named."""
    runs = {}
    for line in open(path, errors="replace"):
        m = LINE.search(line)
        if m and m.group(2) in SUMS:
            label, kernel, rc, done, cyc, s = m.groups()
            runs[(label, kernel)] = dict(rc=int(rc), done=int(done, 16), cyc=[int(x) for x in cyc.split()], sum=int(s))
    per = {}
    for label, _ in runs:
        per[label] = per.get(label, 0) + 1
    full = max(per.values(), default=0)
    for label, n in per.items():
        if n < full:
            print(f"mlaie_report: ignoring label '{label}' ({n} of {full} kernels: a garbled console line)")
    return {k: v for k, v in runs.items() if per[k[0]] == full}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--markdown", action="store_true", help="print a Markdown table")
    ap.add_argument("--expect", action="store_true", help='fail unless cycles match expected.json "board_mlaie"')
    a = ap.parse_args()
    runs = parse(a.log)
    if not runs:
        print(f"mlaie_report: no MLAIE lines in {a.log}")
        return 2
    exp = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "expected.json")))
    board, want = exp["board"], exp.get("board_mlaie", {})
    labels = list(dict.fromkeys(l for l, _ in runs))
    kernels = [k for k in SUMS if any((l, k) in runs for l in labels)]
    bad = 0
    sep = " | " if a.markdown else "  "
    delta = "nightly" in labels and len(labels) > 1
    head = (["kernel"] + [f"{l} (mlir-aie)" for l in labels]
            + [f"{l} vs nightly" for l in labels if delta and l != "nightly"]
            + [f"{l} (aiehlc)" for l in labels if l in board])
    if a.markdown:
        print("| " + " | ".join(head) + " |")
        print("|" + "---|" * len(head))
    else:
        print(sep.join(f"{h:24s}" for h in head))
    for k in kernels:
        cells = [k]
        for l in labels:
            r = runs.get((l, k))
            if r is None:
                cells.append("-")
                continue
            ran = r["rc"] == 0 and r["done"] == 0x600DCAFE and r["sum"] == SUMS[k]
            c = r["cyc"][-1]
            timed = not a.expect or want.get(l, {}).get(k) in (None, c)
            bad += not (ran and timed)
            cell = f"{c}" + (f" ({100.0 * MACS[k] / c:.1f} %)" if k in MACS and c > 0 else "")
            if len(set(r["cyc"])) != 1:
                cell += " calls " + "/".join(map(str, r["cyc"]))
            if not ran:
                cell += f" FAIL(rc={r['rc']} done=0x{r['done']:x} sum={r['sum']} want {SUMS[k]})"
            if not timed:
                cell += f" FAIL(expected {want[l][k]} cycles)"
            cells.append(cell)
        for l in labels:
            if delta and l != "nightly":
                n, p = runs.get(("nightly", k)), runs.get((l, k))
                cells.append(f"{100.0 * (p['cyc'][-1] - n['cyc'][-1]) / n['cyc'][-1]:+.1f} %" if n and p else "-")
        for l in labels:
            if l in board:
                cells.append(str(board[l].get(k, "-")))
        print(("| " + " | ".join(cells) + " |") if a.markdown else sep.join(f"{x:24s}" for x in cells))
    n = sum(1 for l in labels for k in kernels if (l, k) in runs)
    # The loader's own count: fewer parsed runs than it made means lines were lost or garbled on the console.
    m = re.findall(r"MLAIE END (?:PASS|FAIL) \((\d+) of (\d+) runs failed\)", open(a.log, errors="replace").read())
    if m and int(m[-1][1]) != n:
        print(f"mlaie_report: the loader made {m[-1][1]} runs but {n} were read from the log (console lines lost)")
        bad += 1
    print(f"mlaie_report: {'PASS' if not bad else 'FAIL'} ({n - bad} of {n} runs right: completed, checksum"
          + (", cycles as expected.json board_mlaie)" if a.expect else ")"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
