<!-- Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
     SPDX-License-Identifier: Apache-2.0 -->

# One-core kernel test report: llvm-aie patches 0001-0003 on AIE2PS

Question: do the AIE2PS changes of this branch (0001-0003 below, in two commits; the aiehlc repository ships the
same changes as `thirdparty/llvm-aie-patches/0001-0003`) make kernels faster without making any
slower? Answered on seven one-core kernels written the way llvm-aie (Peano / mlir-aie) kernels are usually
written, plus the 16-core `gemm_plan` GEMM. All board numbers: VEK385 vek385-7 (AIE at 1250 MHz), 2026-12-05,
every run GOLDEN PASS with every checksum right; every one of the 4 calls of a kernel gave the same cycle count.

## 1. Compilers

| name | what |
|---|---|
| nightly | llvm-aie nightly `22.0.0.2026120415+f09f544d`, unmodified |
| 0001 | nightly + patch 0001 (accumulator-chain register hints), the toolchain gemm_plan reached 85.3-85.5 % with |
| 0001-0003 | nightly + patches 0001, 0002, 0003 (this branch; this report's result) |

| patch | change | why |
|---|---|---|
| 0001 | `AIE2PSRegisterInfo::getRegAllocationHints`: a 2048-bit accumulator is hinted to the register already given to its MAC chain | without it the allocator rotates chains between registers and undoes the rotation through the stack when all 8 `dm` registers are live |
| 0002 | (a) a chain **tail** (last MAC of a chain, only stored) that is allocated before the rest of its chain is steered away from registers of chains still being allocated; never applied to the allocator's split pieces. (b) the hints also cover 1024-bit (fp32) accumulators. Switches `-aie2ps-acc-chain-hints`, `-aie2ps-acc-chain-hints-1024`, `-aie2ps-acc-tail-steer` | (a) 0001 made the rolled 2 x 4 kernel 20 cycles slower: a tail took another chain's register, that chain's epilogue MACs were evicted and one accumulator went through the stack. (b) bf16 matmuls accumulate in 1024-bit registers, which 0001 did not cover |
| 0003 | new IR pass `AIESinkPreheaderLoads`: invariant vector loads that LICM hoisted to a loop preheader move back next to their use when they exceed the vector register file (768 B) and the loop does not write that memory. `-aie-sink-preheader-loads-bytes` (0 = off) | the unrolled 2 x 4 kernel hoisted all 48 A vectors of a row block out of the column loop; they cannot stay in registers, so they were loaded, stored to the stack and reloaded from it -- the original address is as fast as the stack |

Compiler tests: the three patches apply to `f09f544d` and give exactly the committed tree; new lit tests
`acc-chain-tail-steer.ll` (0 accumulator spills with the steering, 4 without), `acc-chain-fp32-hints.ll`
(`gemm_bf16`'s IR: with the 1024-bit hints fewer than 70 of the 192 MACs write `cml0` and fewer than 60 nop
bundles, without them at least 90 of each -- measured 46 / 32 against 105 / 116) and `sink-preheader-loads.ll`
(sunk / kept when the loop writes the memory / pass off) pass; `llc-pipeline-aie2ps.ll` updated for the new pass;
three tests of the rotation-copy rewriter and of spill-to-cmh pinned to hints off (they check register names the
hints change; the instruction and spill counts are the same). The AIE2PS CodeGen tests run by their RUN lines:
346 pass, 6 fail with the unmodified nightly `llc` as well (not affected by the patches), 128 not runnable
outside lit.

## 2. Kernels

| kernel | file | what it covers | MAC instr per call |
|---|---|---|---|
| `mm_i8_2x2` | `mm_i8.h` | int8 GEMM C[32x64] = A[32x192] B[192x64], `mmul<8,8,8>`, 2 x 2 blocking (4 accumulators), K loop pipelined | 768 |
| `mm_i8_2x4` | `mm_i8.h` | same, 2 x 4 blocking (8 accumulators = every `dm`), K loop pipelined | 768 |
| `mm_i8_2x4_unrolled` | `mm_i8.h` | same, K fully unrolled (gemm_plan's form) | 768 |
| `gemm_i16` | `kmore.h` | int16 GEMM 16x32x96, `mmul<4,4,8>`, 2 x 4 blocking, K loop pipelined | 384 |
| `gemm_bf16` | `kmore.h` | bf16 GEMM 16x32x96 -> fp32, `mmul<8,8,8>`, 2 x 4 blocking, K unrolled: fp32 accumulators | 192 (`vmac.f`) |
| `fir_i16` | `kmore.h` | 16-tap FIR, 1024 int16 outputs, acc64, unaligned sliding loads, 4 chains | 512 |
| `ew_i8` | `kmore.h` | element-wise int8 y = sat8((a*b + 3a) >> 4), 2048 elements: no long accumulator chains | 64 |

`mmcore_bench.cc` and `kbench.cc` (aiehlc repository, `example/llvmaie/mmcore/`) run them on ONE core (1 x 1 mesh, operands resident in the core's memory), 4
calls each, and klog the core cycles of every call; the host compares every output byte with a scalar reference.
"MAC eff" = MAC instructions / cycles (one MAC instruction per cycle is the core's peak).

## 3. Static code (`build.sh`, per call)

bundles / accumulator stack store+load / operand stack store+load:

| kernel | nightly | 0001 | 0001-0003 |
|---|---|---|---|
| `mm_i8_2x2` | 69 / 0 / 0 | 69 / 0 / 0 | 69 / 0 / 0 |
| `mm_i8_2x4` | 95 / 0 / 0 | 100 / 4+4 / 0 | **95 / 0 / 0** |
| `mm_i8_2x4_unrolled` | 305 / 16+16 / 57+65 | 293 / 0 / 57+65 | **239 / 0 / 7+7** |
| `gemm_i16` | 78 / 4+4 / 1+1 | 72 / 0 / 1+1 | 72 / 0 / 1+1 |
| `gemm_bf16` | 483 / 72+72 / 18+18 | 483 / 72+72 / 18+18 | **347** / 96+96 / 18+18 |
| `fir_i16` | 392 / 0 / 115+115 | same | same |
| `ew_i8` | 27 / 0 / 0 | same | same |
| gemm_plan core kernel | -- | 1178 / 56+64 / 0 | 1178 / 56+64 / 0, **byte-identical** to 0001 |

## 4. Board

| kernel | nightly | 0001 | 0001-0003 | 0001-0003 vs nightly |
|---|---|---|---|---|
| `mm_i8_2x2` | 1713 (44.8 %) | 1713 | 1713 | same |
| `mm_i8_2x4` | 1154 (66.6 %) | 1174 (65.4 %) | **1154 (66.6 %)** | same (0001's +20 cycles removed) |
| `mm_i8_2x4_unrolled` | 1164 (66.0 %) | 1064 (72.2 %) | **1021 (75.2 %)** | **-12.3 %** cycles |
| `gemm_i16` | 526 (73.0 %) | 508 (75.6 %) | 508 (75.6 %) | **-3.4 %** |
| `gemm_bf16` | 581 (33.0 %) | 581 | **453 (42.4 %)** | **-22.0 %** |
| `fir_i16` | 3027 | 3027 | 3027 | same |
| `ew_i8` | 581 | 581 | 581 | same |
| gemm_plan 7680x512x2560 int8, 4 x 4 cores | 1.792 ms (54.8 %, 2026-12-04) | 1.150-1.152 ms (85.3-85.5 %) | 1.151 ms median, 1.150 best (**85.39 / 85.45 %**) | |

No kernel got slower than the nightly or than 0001; four got faster. (0001-0003 without the 1024-bit part of
0002 gives the same numbers except `gemm_bf16`, 581: the bf16 gain is that part alone.)

## 5. Where the remaining cycles go

* **`mm_i8_2x4_unrolled`, 1021 cycles**: the code is 221 bundles per 2 x 4 group for 192 MACs (~920 bundles
  executed per call); the ~100 cycles above that are stalls the listing does not show. Two candidates, consistent
  with every measurement here: data-memory bank conflicts and the write-back. A (`0x78000`) and the first 2 KB of B
  (`0x79800`) share one 8 KB bank in this bench's memory map; telling the scheduler that any two loads may
  conflict (`-mllvm -aie-addrspace-none-is-safe=false`) gives 1569 / 1110 / 953 cycles on the three int8 forms
  (-8.4 / -3.8 / -6.7 %), but gemm_plan drops to 70.0 % with it (its loads are in different banks and need the
  pairing) -- a per-kernel option, not a default. The write-back is 32 stores of 512 bits per group with 8
  accumulators live, which leaves no free accumulator to start the next group early; each form loses about 128
  cycles per call that matches one extra cycle per 512-bit accumulator store (hypothesis, not measured by
  counters).
* **`mm_i8_2x4`, 1154 cycles**: the K loop is 8 bundles for 8 MACs (optimal), 21 iterations per group; per group
  ~66 bundles sit outside it (address set-up, pipeline fill and drain, 32 stores) plus the stalls above. The
  existing outer-loop pipeliner (`-aie-enable-outer-loop-pipelining`, after making one assertion a "not
  applicable") gives 1681 / 1150 / 1019 on the three forms -- not worth enabling.
* **`mm_i8_2x2`, 1713 cycles**: the K loop is 7 bundles for 4 MACs: the B address is rebuilt from the base every
  iteration (`mov; padda; vldb`), a serial chain longer than 4 MACs. A loop-strength-reduction / post-increment
  change, not register allocation.
* **`gemm_bf16`, 581 -> 453 cycles, although the accumulator stack moves go UP (72 + 72 -> 96 + 96).** Every
  bundle classified (`bundlemix.py gemm_bf16 out/1.lst out/3.lst`; a stack move in a bundle that also holds a MAC
  costs no cycle -- "hidden" --, one in a bundle without a MAC does -- "exposed"):

  | | nightly / 0001 | 0001-0003 |
  |---|---|---|
  | bundles | 483 | 347 |
  | MAC bundles (192 MACs) | 192 | 192 |
  | nop-only bundles | 88 | **28** |
  | stack move, no MAC | 106 | 81 |
  | other, no MAC (vmov, address, loads) | 97 | 46 |
  | accumulator stack moves, hidden / exposed | 35 / 109 (of 144) | **94 / 98** (of 192) |
  | MACs writing `cml0` | 105 | 46 |
  | MACs whose result goes to another register than their accumulator input | 65 | 31 |

  Without the 1024-bit hints the allocator funnels most of the eight fp32 chains through one register: 105 of
  the 192 MACs write `cml0`, the other chains' values wait in `cmh*` registers or on the stack and are moved in
  (`vmov cml0, cmhN; vmac.f cml0, cml0, ...; vmov cmhN, cml0`). Consecutive MACs then depend on each other through
  `cml0`, and the schedule fills the MAC latency with whole nop bundles (88). With the hints each chain keeps its
  own register, consecutive MACs are independent, and the stack moves -- more of them, because the allocator now
  keeps eight chains apart in 16 1024-bit registers that the fp32 conversion also needs -- sit mostly in MAC
  bundles: 94 of 192 hidden, 98 exposed against 109 before. Of the 136 bundles saved, 60 are nops, 25 stack-only
  bundles and 51 other moves. The board saves 128 cycles, matching the 136 bundles; the ~106 cycles above the 347
  bundles are stalls the listing does not show, as for the int8 kernels. Next to measure: 2 x 2 blocking or K kept
  in a loop (fewer live fp32 accumulators, so fewer stack moves at all).
* **`fir_i16`, 3027 cycles (17 % of one vector MAC per cycle)**: 115 + 115 operand stack moves per call in every
  compiler -- the 2-byte-aligned `load_unaligned_v` of the sliding window expands to shifts with too many live
  vectors. A kernel-side (`sliding_mul`) or compiler-side follow-up, unrelated to the patches.

## 6. Tried and not adopted

| change | result |
|---|---|
| tail steering for every unhinted accumulator (0002 before its restriction) | fixes `mm_i8_2x4`, but gemm_plan's kernel grows 1178 -> 1210 bundles (84.71 % on the board): it also re-colored the allocator's split pieces of spilled accumulators, whose reload / store overlap with the MACs depends on the original choice |
| conservative bank model as default | -4 to -8 % cycles on the int8 one-core forms, gemm_plan 70.0 % |
| outer-loop pipelining | <= 2 % on 2 x 2, ~0 on the others |

## 7. Reproduce

```bash
# static code, three compilers (no board), from this directory
./build.sh $LLVM_AIE_NIGHTLY $LLVM_AIE_0001 $LLVM_AIE_0001_0003
./test.sh $LLVM_AIE_0001_0003 $LLVM_AIE_NIGHTLY      # static regression test: PASS / FAIL
python3 bundlemix.py gemm_bf16 out/1.lst out/3.lst  # section 5's bf16 table
# board: the benches mmcore_bench.cc / kbench.cc and the board runner are in the aiehlc repository
# (example/llvmaie/mmcore/README.md there); their logs are read here with
python3 benchlog.py [--expect] nightly=a.log patched=b.log   # section 4 tables; --expect = the board test
```
