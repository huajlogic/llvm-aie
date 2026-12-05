// Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0
//
// kmore.h -- four more one-core kernels in plain llvm-aie (Peano) style, each a different direction from the
// int8 matmul of mm_i8.h, to check a compiler change beyond the kernel it was written for:
//
//   gemm_i16   int16 x int16 -> int32 GEMM, aie::mmul<4,4,8> (128 MACs / instruction), 2 x 4 blocking:
//              eight 2048-bit accumulators, K loop software pipelined.
//   gemm_bf16  bf16 x bf16 -> fp32 GEMM, aie::mmul<8,8,8> (512 MACs / instruction), 2 x 4 blocking, K unrolled:
//              eight fp32 accumulators.
//   fir_i16    16-tap FIR, int16 data and taps, 64-bit accumulation, 4 output vectors per step: unaligned
//              (sliding) loads, scalar x vector MACs, shift-round-saturate to int16.
//   ew_i8      element-wise int8 y = sat8((a * b + 3 * a) >> 4): no long accumulator chains, load / store bound.
//
// Operands are pre-tiled by the host as each kernel reads them (see mlir-aie/mlaie_core.cc). Everything is a plain
// function with extern "C" linkage and __restrict pointers, compiled with clang++ -O2 for aie2ps.
#ifndef KMORE_H
#define KMORE_H

#include <aie_api/aie.hpp>
#include <stdint.h>

#define KM_M 16       // GEMM rows (both GEMMs)
#define KM_N 32       // GEMM columns
#define KM_K 96       // GEMM depth
#define KM_FIR_N 1024 // FIR outputs
#define KM_FIR_T 16   // FIR taps
#define KM_FIR_SHIFT 6
#define KM_EW_N 2048 // element-wise length
#define KM_EW_SHIFT 4

#if defined(__chess__)
#define KM_LOOP_MIN(x) [[using chess: min_loop_count(x)]]
#define KM_UNROLL_FULL [[using chess: unroll_loop()]]
#else
#define KM_PRAGMA(x) _Pragma(#x)
#define KM_LOOP_MIN(x) KM_PRAGMA(clang loop min_iteration_count(x))
#define KM_UNROLL_FULL KM_PRAGMA(clang loop unroll(full))
#endif

// A [M/4][K/4][4 x 4], B [K/4][N/8][4 x 8], C int32 [M/4][N/8][4 x 8], all tiles row-major.
extern "C" __attribute__((noinline)) void gemm_i16(const int16_t *__restrict pA, const int16_t *__restrict pB,
                                                   int32_t *__restrict pC) {
    using MM = aie::mmul<4, 4, 8, int16_t, int16_t>;
    constexpr unsigned MT = KM_M / 4, KT = KM_K / 4, NT = KM_N / 8;
    for (unsigned z = 0; z < MT; z += 2)
        for (unsigned j = 0; j < NT; j += 4) {
            const int16_t *__restrict a0 = pA + z * KT * 16;
            const int16_t *__restrict a1 = a0 + KT * 16;
            const int16_t *__restrict b = pB + j * 32;
            MM c00, c01, c02, c03, c10, c11, c12, c13;
            {
                const auto va0 = aie::load_v<16>(a0), va1 = aie::load_v<16>(a1);
                const auto vb0 = aie::load_v<32>(b), vb1 = aie::load_v<32>(b + 32);
                const auto vb2 = aie::load_v<32>(b + 64), vb3 = aie::load_v<32>(b + 96);
                c00.mul(va0, vb0);
                c01.mul(va0, vb1);
                c02.mul(va0, vb2);
                c03.mul(va0, vb3);
                c10.mul(va1, vb0);
                c11.mul(va1, vb1);
                c12.mul(va1, vb2);
                c13.mul(va1, vb3);
            }
            KM_LOOP_MIN(8)
            for (unsigned k = 1; k < KT; k++) {
                const int16_t *__restrict bk = b + k * NT * 32;
                const auto va0 = aie::load_v<16>(a0 + k * 16), va1 = aie::load_v<16>(a1 + k * 16);
                const auto vb0 = aie::load_v<32>(bk), vb1 = aie::load_v<32>(bk + 32);
                const auto vb2 = aie::load_v<32>(bk + 64), vb3 = aie::load_v<32>(bk + 96);
                c00.mac(va0, vb0);
                c01.mac(va0, vb1);
                c02.mac(va0, vb2);
                c03.mac(va0, vb3);
                c10.mac(va1, vb0);
                c11.mac(va1, vb1);
                c12.mac(va1, vb2);
                c13.mac(va1, vb3);
            }
            int32_t *__restrict r0 = pC + (z * NT + j) * 32;
            int32_t *__restrict r1 = r0 + NT * 32;
            aie::store_v(r0, c00.template to_vector<int32_t>());
            aie::store_v(r0 + 32, c01.template to_vector<int32_t>());
            aie::store_v(r0 + 64, c02.template to_vector<int32_t>());
            aie::store_v(r0 + 96, c03.template to_vector<int32_t>());
            aie::store_v(r1, c10.template to_vector<int32_t>());
            aie::store_v(r1 + 32, c11.template to_vector<int32_t>());
            aie::store_v(r1 + 64, c12.template to_vector<int32_t>());
            aie::store_v(r1 + 96, c13.template to_vector<int32_t>());
        }
}

// A [M/8][K/8][8 x 8] bf16, B [K/8][N/8][8 x 8] bf16, C fp32 [M/8][N/8][8 x 8]. M = 16, N = 32: one 2 x 4 group.
extern "C" __attribute__((noinline)) void gemm_bf16(const bfloat16 *__restrict pA, const bfloat16 *__restrict pB,
                                                    float *__restrict pC) {
    using MM = aie::mmul<8, 8, 8, bfloat16, bfloat16>;
    constexpr unsigned KT = KM_K / 8, NT = KM_N / 8;
    const bfloat16 *__restrict a0 = pA;
    const bfloat16 *__restrict a1 = pA + KT * 64;
    MM c00, c01, c02, c03, c10, c11, c12, c13;
    {
        const auto va0 = aie::load_v<64>(a0), va1 = aie::load_v<64>(a1);
        const auto vb0 = aie::load_v<64>(pB), vb1 = aie::load_v<64>(pB + 64);
        const auto vb2 = aie::load_v<64>(pB + 128), vb3 = aie::load_v<64>(pB + 192);
        c00.mul(va0, vb0);
        c01.mul(va0, vb1);
        c02.mul(va0, vb2);
        c03.mul(va0, vb3);
        c10.mul(va1, vb0);
        c11.mul(va1, vb1);
        c12.mul(va1, vb2);
        c13.mul(va1, vb3);
    }
    KM_UNROLL_FULL
    for (unsigned k = 1; k < KT; k++) {
        const bfloat16 *__restrict bk = pB + k * NT * 64;
        const auto va0 = aie::load_v<64>(a0 + k * 64), va1 = aie::load_v<64>(a1 + k * 64);
        const auto vb0 = aie::load_v<64>(bk), vb1 = aie::load_v<64>(bk + 64);
        const auto vb2 = aie::load_v<64>(bk + 128), vb3 = aie::load_v<64>(bk + 192);
        c00.mac(va0, vb0);
        c01.mac(va0, vb1);
        c02.mac(va0, vb2);
        c03.mac(va0, vb3);
        c10.mac(va1, vb0);
        c11.mac(va1, vb1);
        c12.mac(va1, vb2);
        c13.mac(va1, vb3);
    }
    aie::store_v(pC, c00.template to_vector<float>());
    aie::store_v(pC + 64, c01.template to_vector<float>());
    aie::store_v(pC + 128, c02.template to_vector<float>());
    aie::store_v(pC + 192, c03.template to_vector<float>());
    aie::store_v(pC + 256, c10.template to_vector<float>());
    aie::store_v(pC + 320, c11.template to_vector<float>());
    aie::store_v(pC + 384, c12.template to_vector<float>());
    aie::store_v(pC + 448, c13.template to_vector<float>());
}

// y[i] = sat16(floor(sum_t x[i + t] * h[t] / 2^SHIFT)), i < FIR_N; x holds FIR_N + FIR_T samples.
extern "C" __attribute__((noinline)) void fir_i16(const int16_t *__restrict x, const int16_t *__restrict h,
                                                  int16_t *__restrict y) {
    aie::set_rounding(aie::rounding_mode::floor);
    aie::set_saturation(aie::saturation_mode::saturate);
    KM_LOOP_MIN(4)
    for (unsigned i = 0; i < KM_FIR_N; i += 128) {
        aie::accum<acc64, 32> s0 = aie::mul<acc64>(aie::load_v<32>(x + i), h[0]);
        aie::accum<acc64, 32> s1 = aie::mul<acc64>(aie::load_v<32>(x + i + 32), h[0]);
        aie::accum<acc64, 32> s2 = aie::mul<acc64>(aie::load_v<32>(x + i + 64), h[0]);
        aie::accum<acc64, 32> s3 = aie::mul<acc64>(aie::load_v<32>(x + i + 96), h[0]);
        KM_UNROLL_FULL
        for (unsigned t = 1; t < KM_FIR_T; t++) {
            const int16_t c = h[t];
            s0 = aie::mac(s0, aie::load_unaligned_v<32>(x + i + t, 2), c);
            s1 = aie::mac(s1, aie::load_unaligned_v<32>(x + i + 32 + t, 2), c);
            s2 = aie::mac(s2, aie::load_unaligned_v<32>(x + i + 64 + t, 2), c);
            s3 = aie::mac(s3, aie::load_unaligned_v<32>(x + i + 96 + t, 2), c);
        }
        aie::store_v(y + i, s0.template to_vector<int16_t>(KM_FIR_SHIFT));
        aie::store_v(y + i + 32, s1.template to_vector<int16_t>(KM_FIR_SHIFT));
        aie::store_v(y + i + 64, s2.template to_vector<int16_t>(KM_FIR_SHIFT));
        aie::store_v(y + i + 96, s3.template to_vector<int16_t>(KM_FIR_SHIFT));
    }
}

// y[i] = sat8(floor((a[i] * b[i] + 3 * a[i]) / 2^SHIFT)), i < EW_N.
extern "C" __attribute__((noinline)) void ew_i8(const int8_t *__restrict a, const int8_t *__restrict b,
                                                int8_t *__restrict y) {
    aie::set_rounding(aie::rounding_mode::floor);
    aie::set_saturation(aie::saturation_mode::saturate);
    KM_LOOP_MIN(8)
    for (unsigned i = 0; i < KM_EW_N; i += 64) {
        const aie::vector<int8_t, 64> va = aie::load_v<64>(a + i), vb = aie::load_v<64>(b + i);
        aie::accum<acc32, 64> s = aie::mul(va, vb);
        s = aie::mac(s, va, (int8_t)3);
        aie::store_v(y + i, s.template to_vector<int8_t>(KM_EW_SHIFT));
    }
}

#endif
