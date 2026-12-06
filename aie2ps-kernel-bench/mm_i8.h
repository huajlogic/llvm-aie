// Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0
//
// mm_i8.h -- a single-core int8 x int8 -> int32 matrix multiply written the way llvm-aie (Peano)
// kernels are usually written (mlir-aie aie_kernels style): plain C++ on the AIE API, an
// `extern "C"` entry per variant, operands pre-tiled in mmul order, no aiehlc constructs.
// mm_i8.cc compiles it alone with clang++ --target=aie2ps-none-unknown-elf; mmcore_bench.cc
// runs it on one core of the board and measures its cycles.
//
//   A [M/8][K/8][8 x 8]  row-major 8 x 8 tiles of the M x K matrix
//   B [K/8][N/8][8 x 8]  row-major 8 x 8 tiles of the K x N matrix
//   C [M/8][N/8][8 x 8]  int32
//
// Three forms of the same product:
//   mm_i8_2x2:          2 x 2 output tiles per K loop -> 4 accumulators live
//   mm_i8_2x4:          2 x 4 output tiles per K loop -> 8 accumulators live = every dm register
//   mm_i8_2x4_unrolled: mm_i8_2x4 with the K loop fully unrolled
// The 2 x 4 form feeds 8 MACs from 6 loads per K step (2 x 2: 4 MACs from 4 loads), so it is the
// one that can reach the core's one-MAC-per-cycle peak -- and the one whose accumulators the
// register allocator must keep in place across the loop back edge (thirdparty/llvm-aie-patches/0001).
#pragma once

#include <stdint.h>

#include <aie_api/aie.hpp>

#ifndef MM_M
#define MM_M 32
#endif
#ifndef MM_K
#define MM_K 192
#endif
#ifndef MM_N
#define MM_N 64
#endif

// Loop hints in the form mlir-aie's aie_kernel_utils.h spells them.
#if defined(__chess__)
#define MM_PREPARE_FOR_PIPELINING [[using chess: prepare_for_pipelining]]
#define MM_LOOP_MIN_ITERATION_COUNT(x) [[using chess: min_loop_count(x)]]
#define MM_LOOP_UNROLL_FULL [[using chess: flatten_loop]]
#else
#define MM_PREPARE_FOR_PIPELINING
#define MM_LOOP_MIN_ITERATION_COUNT(x) _Pragma("clang loop min_iteration_count(8)")
#define MM_LOOP_UNROLL_FULL _Pragma("clang loop unroll(full)")
#endif

using mm_i8_mmul = aie::mmul<8, 8, 8, int8_t, int8_t>; // one mac_8x8_8x8 = 512 MACs on AIE2PS

template <unsigned M, unsigned K, unsigned N>
static inline void mm_i8_2x2_impl(const int8_t *__restrict pA, const int8_t *__restrict pB, int32_t *__restrict pC) {
    constexpr unsigned KT = K / 8, NT = N / 8;
    static_assert(M % 16 == 0 && N % 16 == 0 && K % 16 == 0, "2 x 2 blocking");
    for (unsigned z = 0; z < M / 8; z += 2)
        for (unsigned j = 0; j < NT; j += 2) {
            const int8_t *__restrict a0 = pA + z * KT * 64;
            const int8_t *__restrict a1 = a0 + KT * 64;
            const int8_t *__restrict b = pB + j * 64;
            mm_i8_mmul c00, c01, c10, c11;
            {
                const aie::vector<int8_t, 64> va0 = aie::load_v<64>(a0), va1 = aie::load_v<64>(a1);
                const aie::vector<int8_t, 64> vb0 = aie::load_v<64>(b), vb1 = aie::load_v<64>(b + 64);
                c00.mul(va0, vb0);
                c01.mul(va0, vb1);
                c10.mul(va1, vb0);
                c11.mul(va1, vb1);
            }
            MM_PREPARE_FOR_PIPELINING
            MM_LOOP_MIN_ITERATION_COUNT(8)
            for (unsigned k = 1; k < KT; k++) {
                const aie::vector<int8_t, 64> va0 = aie::load_v<64>(a0 + k * 64);
                const aie::vector<int8_t, 64> va1 = aie::load_v<64>(a1 + k * 64);
                const aie::vector<int8_t, 64> vb0 = aie::load_v<64>(b + k * NT * 64);
                const aie::vector<int8_t, 64> vb1 = aie::load_v<64>(b + k * NT * 64 + 64);
                c00.mac(va0, vb0);
                c01.mac(va0, vb1);
                c10.mac(va1, vb0);
                c11.mac(va1, vb1);
            }
            int32_t *__restrict c0 = pC + (z * NT + j) * 64;
            int32_t *__restrict c1 = c0 + NT * 64;
            aie::store_v(c0, c00.template to_vector<int32_t>());
            aie::store_v(c0 + 64, c01.template to_vector<int32_t>());
            aie::store_v(c1, c10.template to_vector<int32_t>());
            aie::store_v(c1 + 64, c11.template to_vector<int32_t>());
        }
}

// One K step of the 2 x 4 block: 6 operand loads, 8 MACs.
static inline __attribute__((always_inline)) void
mm_i8_2x4_step(const int8_t *__restrict pa0, const int8_t *__restrict pa1, const int8_t *__restrict bk, mm_i8_mmul &c00,
               mm_i8_mmul &c01, mm_i8_mmul &c02, mm_i8_mmul &c03, mm_i8_mmul &c10, mm_i8_mmul &c11, mm_i8_mmul &c12,
               mm_i8_mmul &c13) {
    const aie::vector<int8_t, 64> va0 = aie::load_v<64>(pa0), va1 = aie::load_v<64>(pa1);
    const aie::vector<int8_t, 64> vb0 = aie::load_v<64>(bk), vb1 = aie::load_v<64>(bk + 64);
    const aie::vector<int8_t, 64> vb2 = aie::load_v<64>(bk + 128), vb3 = aie::load_v<64>(bk + 192);
    c00.mac(va0, vb0);
    c01.mac(va0, vb1);
    c02.mac(va0, vb2);
    c03.mac(va0, vb3);
    c10.mac(va1, vb0);
    c11.mac(va1, vb1);
    c12.mac(va1, vb2);
    c13.mac(va1, vb3);
}

template <unsigned M, unsigned K, unsigned N, bool UNROLL_K>
static inline void mm_i8_2x4_impl(const int8_t *__restrict pA, const int8_t *__restrict pB, int32_t *__restrict pC) {
    constexpr unsigned KT = K / 8, NT = N / 8;
    static_assert(M % 16 == 0 && N % 32 == 0 && K % 16 == 0, "2 x 4 blocking");
    for (unsigned z = 0; z < M / 8; z += 2)
        for (unsigned j = 0; j < NT; j += 4) {
            const int8_t *__restrict a0 = pA + z * KT * 64;
            const int8_t *__restrict a1 = a0 + KT * 64;
            const int8_t *__restrict b = pB + j * 64;
            mm_i8_mmul c00, c01, c02, c03, c10, c11, c12, c13;
            {
                const aie::vector<int8_t, 64> va0 = aie::load_v<64>(a0), va1 = aie::load_v<64>(a1);
                const aie::vector<int8_t, 64> vb0 = aie::load_v<64>(b), vb1 = aie::load_v<64>(b + 64);
                const aie::vector<int8_t, 64> vb2 = aie::load_v<64>(b + 128), vb3 = aie::load_v<64>(b + 192);
                c00.mul(va0, vb0);
                c01.mul(va0, vb1);
                c02.mul(va0, vb2);
                c03.mul(va0, vb3);
                c10.mul(va1, vb0);
                c11.mul(va1, vb1);
                c12.mul(va1, vb2);
                c13.mul(va1, vb3);
            }
            if constexpr (UNROLL_K) {
                MM_LOOP_UNROLL_FULL
                for (unsigned k = 1; k < KT; k++)
                    mm_i8_2x4_step(a0 + k * 64, a1 + k * 64, b + k * NT * 64, c00, c01, c02, c03, c10, c11, c12, c13);
            } else {
                MM_PREPARE_FOR_PIPELINING
                MM_LOOP_MIN_ITERATION_COUNT(8)
                for (unsigned k = 1; k < KT; k++)
                    mm_i8_2x4_step(a0 + k * 64, a1 + k * 64, b + k * NT * 64, c00, c01, c02, c03, c10, c11, c12, c13);
            }
            int32_t *__restrict c0 = pC + (z * NT + j) * 64;
            int32_t *__restrict c1 = c0 + NT * 64;
            aie::store_v(c0, c00.template to_vector<int32_t>());
            aie::store_v(c0 + 64, c01.template to_vector<int32_t>());
            aie::store_v(c0 + 128, c02.template to_vector<int32_t>());
            aie::store_v(c0 + 192, c03.template to_vector<int32_t>());
            aie::store_v(c1, c10.template to_vector<int32_t>());
            aie::store_v(c1 + 64, c11.template to_vector<int32_t>());
            aie::store_v(c1 + 128, c12.template to_vector<int32_t>());
            aie::store_v(c1 + 192, c13.template to_vector<int32_t>());
        }
}

extern "C" {
// The entry points: what an mlir-aie design would call from its core body.
__attribute__((noinline)) void mm_i8_2x2(const int8_t *__restrict a, const int8_t *__restrict b,
                                         int32_t *__restrict c) {
    mm_i8_2x2_impl<MM_M, MM_K, MM_N>(a, b, c);
}
__attribute__((noinline)) void mm_i8_2x4(const int8_t *__restrict a, const int8_t *__restrict b,
                                         int32_t *__restrict c) {
    mm_i8_2x4_impl<MM_M, MM_K, MM_N, false>(a, b, c);
}
// The same block with the K loop fully unrolled (gemm_plan's form): no loop overhead, but all
// eight accumulators stay live across the whole straight-line body.
__attribute__((noinline)) void mm_i8_2x4_unrolled(const int8_t *__restrict a, const int8_t *__restrict b,
                                                  int32_t *__restrict c) {
    mm_i8_2x4_impl<MM_M, MM_K, MM_N, true>(a, b, c);
}
}
