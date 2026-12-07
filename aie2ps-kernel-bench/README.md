<!-- Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
     SPDX-License-Identifier: Apache-2.0 -->

# AIE2PS one-core kernel bench for the accumulator-chain / load-sinking changes

This directory checks the AIE2PS changes of this branch on real kernels. They are two commits, but three
changes, numbered as the aiehlc repository ships them (`thirdparty/llvm-aie-patches/0001-0003`):

| change | commit | what |
|---|---|---|
| 0001 | `[AIE2PS] Keep accumulator chains in one register with allocation hints` | `AIE2PSRegisterInfo::getRegAllocationHints`: a 2048-bit accumulator is hinted to the register its MAC chain already has |
| 0002 | `[AIE2PS] Accumulator chain hints: steer chain tails, cover 1024-bit accumulators` (first part) | a chain tail allocated before its chain is steered away from registers still needed; the hints also cover 1024-bit (fp32) accumulators. Switches `-aie2ps-acc-chain-hints`, `-aie2ps-acc-chain-hints-1024`, `-aie2ps-acc-tail-steer` |
| 0003 | the same commit (second part, `[AIE2PS] Sink invariant preheader vector loads back into the loop`) | new IR pass `AIESinkPreheaderLoads`: hoisted invariant vector loads that exceed the vector register file (768 B) move back next to their use. `-aie-sink-preheader-loads-bytes` (0 = off) |

Seven kernels, each one `extern "C"` function written the usual llvm-aie (Peano) way with the AIE API, compiled
with the nightly (`f09f544d`), with 0001 only and with 0001-0003 (this branch), and measured on one core of a VEK385. **The full
analysis is [REPORT.md](REPORT.md).**

## Kernels

| kernel | data types | what it covers | expected effect of the commits |
|---|---|---|---|
| `mm_i8_2x2` | int8 x int8 -> int32 | GEMM 32 x 64 x 192, `mmul<8,8,8>`, 4 accumulators | none (control: registers not scarce) |
| `mm_i8_2x4` | int8 x int8 -> int32 | same, 8 accumulators (every `dm`), K loop pipelined | 0002 removes a 0001 regression |
| `mm_i8_2x4_unrolled` | int8 x int8 -> int32 | same, K fully unrolled | 0001 (no rotation through the stack) + 0003 (no hoisted A vectors) |
| `gemm_i16` | int16 x int16 -> int32 | GEMM 16 x 32 x 96, `mmul<4,4,8>`, 2 x 4 | 0001 on a second data type |
| `gemm_bf16` | bf16 x bf16 -> fp32 | GEMM 16 x 32 x 96, `mmul<8,8,8>`, fp32 accumulators in 1024-bit `cm` | 0002's 1024-bit hints |
| `fir_i16` | int16 -> int16 (acc64) | 16-tap FIR over 1024 samples, unaligned sliding loads | none (control: operand pressure, not accumulators) |
| `ew_i8` | int8 -> int8 | element-wise `sat8((a*b + 3a) >> 4)` over 2048 elements | none (control: no MAC chains) |

`mm_i8.h` / `kmore.h` hold the kernels, `mm_i8.cc` / `kmore.cc` make them translation units.

## Tests

```bash
export XILINX_VITIS=/path/Vitis          # AIE API headers ($XILINX_VITIS/aietools/include)
./test.sh <llvm-aie install with this branch> [<llvm-aie nightly install>]
```

* `test.sh` compiles both files (`clang++ --target=aie2ps-none-unknown-elf -O2 -c`, `build.sh`) and checks each
  kernel's bundles, MAC instructions and accumulator / operand stack stores and loads against `expected.json`
  exactly (`check_static.py`). With the nightly given too, it fails if any kernel has more bundles than with the
  nightly. It fails on a 0001-only compiler (`mm_i8_2x4` 100 bundles instead of 95).
* Board: `benchlog.py --expect nightly=<log> patched=<log>` reads the logs of the board benches (`mmcore_bench.cc`,
  `kbench.cc` in the aiehlc repository, `example/llvmaie/mmcore/`) and fails unless every kernel gives exactly its
  expected cycles, every output checksum matches and the run says GOLDEN PASS. A one-core kernel with resident
  operands is deterministic: all four calls of a kernel give the same count.
* Lit tests of the commits: `llvm/test/CodeGen/AIE/aie2ps/acc-chain-tail-steer.ll` (`mm_i8_2x4`'s IR),
  `acc-chain-fp32-hints.ll` (`gemm_bf16`'s IR), `sink-preheader-loads.ll`.
* Through mlir-aie: `mlir-aie/mlaie_bench.sh` builds every kernel as an mlir-aie design for one VE3858 core with
  `aiecc` and the llvm-aie under test, checks the static counts and runs them on a VEK385 with a loader on plain
  aie-rt (baremetal, or under Linux with the kernel's AI Engine driver); see [mlir-aie/README.md](mlir-aie/README.md). Same kernel code, the same four
  kernels faster (2 x 4 unrolled -18.5 %, bf16 -25.4 %, int16 -3.7 %).
* `bundlemix.py <function> <listing>...` classifies every bundle of a function (MAC / nop only / stack move /
  other) and splits stack moves into hidden (in a MAC bundle) and exposed.

## Results (VEK385 vek385-7, AIE 1250 MHz, 2026-12-05; GOLDEN PASS and every checksum right in every build)

Core cycles per call, fewer is better (in brackets: MAC instructions / cycles; 100 % = one MAC every cycle):

| kernel | nightly | 0001 | 0001-0003 | 0001-0003 vs nightly |
|---|---|---|---|---|
| `mm_i8_2x2` | 1713 (44.8 %) | 1713 | 1713 | same |
| `mm_i8_2x4` | 1154 (66.6 %) | 1174 (65.4 %) | **1154 (66.6 %)** | same (0001's +20 removed) |
| `mm_i8_2x4_unrolled` | 1164 (66.0 %) | 1064 (72.2 %) | **1021 (75.2 %)** | **-12.3 %** |
| `gemm_i16` | 526 (73.0 %) | 508 (75.6 %) | 508 (75.6 %) | **-3.4 %** |
| `gemm_bf16` | 581 (33.0 %) | 581 | **453 (42.4 %)** | **-22.0 %** |
| `fir_i16` | 3027 | 3027 | 3027 | same |
| `ew_i8` | 581 | 581 | 581 | same |

A 16-core int8 GEMM (7680 x 512 x 2560, aiehlc's `gemm_plan`) built with these compilers: 54.8 % of the VEK385
peak with the nightly, 85.3-85.5 % with 0001, 85.39 % median / 85.45 % best with 0001-0003 (its kernel compiles
byte-identically with 0001 and with 0001-0003).

Static code per call (bundles; accumulator stack stores + loads; operand stack stores + loads):

| kernel | nightly | 0001-0003 |
|---|---|---|
| `mm_i8_2x2` | 69; 0; 0 | 69; 0; 0 (identical code) |
| `mm_i8_2x4` | 95; 0; 0 | 95; 0; 0 (identical code) |
| `mm_i8_2x4_unrolled` | 305; 16+16; 57+65 | **239; 0; 7+7** |
| `gemm_i16` | 78; 4+4; 1+1 | **72; 0; 1+1** |
| `gemm_bf16` | 483; 72+72; 18+18 | **347**; 96+96; 18+18 |
| `fir_i16` | 392; 0; 115+115 | identical code |
| `ew_i8` | 27; 0; 0 | identical code |

## What the results mean

**No kernel got slower, four got faster**, on the board and in the static code. The three controls compile to
instruction-for-instruction the same code, so the commits do nothing where they have nothing to do.

* **`mm_i8_2x4_unrolled`, -12.3 %**: with all 8 accumulators live the nightly rotates MAC chains between
  registers and moves accumulators through the stack (16 + 16); 0001 keeps each chain in one register. LICM also
  hoists all 48 A vectors of a row block out of the column loop, which cannot stay in registers and go through
  the stack (57 + 65); 0003 moves them back next to their use (7 + 7 left).
* **`mm_i8_2x4`, back to the nightly's 1154**: 0001 alone made it 20 cycles slower (a chain tail took another
  chain's register, which then spilled); 0002's tail steering removes that. The K loop is already 8 bundles for
  8 MACs; what remains is outside the loop.
* **`gemm_i16`, -3.4 %**: the same rotation on an int16 mmul, 4 + 4 accumulator stack moves gone.
* **`gemm_bf16`, -22 %, although its accumulator stack moves go up (72 + 72 -> 96 + 96)**: without the 1024-bit
  hints 105 of the 192 MACs write the same register `cml0` (the other chains wait in `cmh*` and are moved in and
  out), consecutive MACs depend on each other and the schedule fills the latency with 88 nop-only bundles. With
  them each chain keeps its register: 28 nop bundles, and 94 of the 192 stack moves ride in a bundle that also
  issues a MAC, so only 98 cost a bundle against 109 before. 136 bundles saved, 128 cycles on the board. This is
  why the "no loss" rule of `test.sh` compares bundles, not spill counts.

Not improved, and why (REPORT.md sections 5-6): `mm_i8_2x2` is bound by its B address arithmetic (loop strength
reduction, not register allocation); `fir_i16` by its unaligned sliding loads (operand spills in every
compiler); part of the int8 kernels' remaining cycles are memory bank stalls that
`-aie-addrspace-none-is-safe=false` removes on one core but that would cost the 16-core GEMM 15 points as a
default.
