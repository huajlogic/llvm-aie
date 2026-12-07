// Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0
//
// mlaie_core.cc -- the core side of the mlir-aie bench: one entry per kernel,
//
//   extern "C" void mlaie_<kernel>(int8_t *a, int8_t *b, int8_t *c, int32_t *res)
//
// which an mlir-aie design (mlaie_design.py) calls once from its core body on three buffers of the core's own memory
// (a 6144 B, b 12288 B, c 8192 B -- the operands stay resident, no DMA). The entry fills a / b with exactly the bytes
// the aiehlc board benches give the same kernel (mmcore_host.h / kbench_host.h: same generator, same packing), calls
// the kernel MLAIE_REPS times, timing every call with the core's cycle counter, and writes into res:
//
//   res[0]               0x600DCAFE (the run completed)
//   res[1 .. REPS]       core cycles of each call
//   res[REPS + 1]        checksum of the output, the same formula and region as the board benches' SUMn
//
// Build (mlaie_bench.sh does it): clang++ --target=aie2ps-none-unknown-elf -O2 -std=c++20 -DMLAIE_GROUP_MM (mm_i8.h)
// or -DMLAIE_GROUP_KMORE (kmore.h): the kernels compile exactly as build.sh compiles them for the static test.
#include <stdint.h>

#include <aie_api/aie.hpp>

#if defined(MLAIE_GROUP_MM)
#include "../mm_i8.h"
#elif defined(MLAIE_GROUP_KMORE)
#include "../kmore.h"
#else
#error "define MLAIE_GROUP_MM or MLAIE_GROUP_KMORE"
#endif

#ifndef MLAIE_REPS
#define MLAIE_REPS 4
#endif
#define MLAIE_DONE 0x600DCAFE

namespace {

// The checksum the board benches klog: sum of w[i] * (i % 7 + 1) over n int32 words, wrapping.
int32_t checksum(const int8_t *p, int n) {
    const int32_t *w = (const int32_t *)p;
    uint32_t s = 0;
    for (int i = 0; i < n; i++)
        s += (uint32_t)w[i] * (uint32_t)(i % 7 + 1);
    return (int32_t)s;
}

template <class F> void timed(F call, int32_t *res) {
    for (int r = 0; r < MLAIE_REPS; r++) {
        const unsigned long long t0 = aie::tile::current().cycles();
        call();
        const unsigned long long t1 = aie::tile::current().cycles();
        res[1 + r] = (int32_t)(t1 - t0);
    }
}

#if defined(MLAIE_GROUP_MM)
// mmcore_host.h mmc_init + mmc_pack: one LCG stream, A (M x K) then B (K x N) in row-major order, stored in 8 x 8
// tiles.
void fill(int8_t *a, int8_t *b) {
    unsigned s = 12345;
    for (int i = 0; i < MM_M * MM_K; i++) {
        s = s * 1103515245u + 12345u;
        const int r = i / MM_K, c = i % MM_K;
        a[((r / 8) * (MM_K / 8) + c / 8) * 64 + (r % 8) * 8 + c % 8] = (int8_t)((s >> 16) & 0xff);
    }
    for (int i = 0; i < MM_K * MM_N; i++) {
        s = s * 1103515245u + 12345u;
        const int r = i / MM_N, c = i % MM_N;
        b[((r / 8) * (MM_N / 8) + c / 8) * 64 + (r % 8) * 8 + c % 8] = (int8_t)((s >> 16) & 0xff);
    }
}
#define MLAIE_SUM_OFF 0
#define MLAIE_SUM_WORDS (MM_M * MM_N)
#else
// kbench_host.h kb_init: one LCG stream (seed 2026) drawing bf16 and int16 values in turn, packed as each kernel
// reads them; the first 16 int16 of B (the fir taps) brought to [-64, 63].
unsigned kb_seed;
int kb_rand(int lo, int hi) {
    kb_seed = kb_seed * 1103515245u + 12345u;
    return lo + (int)((kb_seed >> 16) % (unsigned)(hi - lo + 1));
}
// bf16 bits of a small integer (|v| <= 8: exact), without scalar float on the core.
uint16_t kb_bf16(int v) {
    if (v == 0)
        return 0;
    const unsigned sign = v < 0 ? 0x8000u : 0u, m = (unsigned)(v < 0 ? -v : v);
    int e = 0;
    while ((m >> (e + 1)) != 0)
        e++;
    return (uint16_t)(sign | (unsigned)(127 + e) << 7 | ((m << (7 - e)) & 0x7fu));
}
void fill(int8_t *a, int8_t *b) {
    kb_seed = 2026;
    uint16_t *a16 = (uint16_t *)a, *b16 = (uint16_t *)b;
    int16_t *ai = (int16_t *)(a + 3072), *bi = (int16_t *)(b + 6144);
    for (int i = 0; i < KM_M * KM_K; i++) {
        const int r = i / KM_K, k = i % KM_K;
        a16[((r / 8) * (KM_K / 8) + k / 8) * 64 + (r % 8) * 8 + k % 8] = kb_bf16(kb_rand(-8, 8));
        ai[((r / 4) * (KM_K / 4) + k / 4) * 16 + (r % 4) * 4 + k % 4] = (int16_t)kb_rand(-512, 511);
    }
    for (int i = 0; i < KM_K * KM_N; i++) {
        const int k = i / KM_N, n = i % KM_N;
        b16[((k / 8) * (KM_N / 8) + n / 8) * 64 + (k % 8) * 8 + n % 8] = kb_bf16(kb_rand(-8, 8));
        bi[((k / 4) * (KM_N / 8) + n / 8) * 32 + (k % 4) * 8 + n % 8] = (int16_t)kb_rand(-512, 511);
    }
    for (int t = 0; t < KM_FIR_T; t++)
        bi[t] = (int16_t)(bi[t] % 64);
}
// kbench_host.h's c layout: kernel v writes (and is summed over) the 2048 bytes at v * 2048.
#define MLAIE_SUM_WORDS 512
#endif

} // namespace

#if defined(MLAIE_GROUP_MM)
#define MLAIE_ENTRY(name)                                                                                              \
    extern "C" void mlaie_##name(int8_t *a, int8_t *b, int8_t *c, int32_t *res) {                                      \
        fill(a, b);                                                                                                    \
        timed([&] { name(a, b, (int32_t *)c); }, res);                                                                 \
        res[MLAIE_REPS + 1] = checksum(c, MLAIE_SUM_WORDS);                                                            \
        res[0] = MLAIE_DONE;                                                                                           \
    }
MLAIE_ENTRY(mm_i8_2x2)
MLAIE_ENTRY(mm_i8_2x4)
MLAIE_ENTRY(mm_i8_2x4_unrolled)
#else
#define MLAIE_ENTRY(name, off, call)                                                                                   \
    extern "C" void mlaie_##name(int8_t *a, int8_t *b, int8_t *c, int32_t *res) {                                      \
        fill(a, b);                                                                                                    \
        timed([&] { call; }, res);                                                                                     \
        res[MLAIE_REPS + 1] = checksum(c + (off), MLAIE_SUM_WORDS);                                                    \
        res[0] = MLAIE_DONE;                                                                                           \
    }
MLAIE_ENTRY(gemm_i16, 0, gemm_i16((const int16_t *)(a + 3072), (const int16_t *)(b + 6144), (int32_t *)c))
MLAIE_ENTRY(gemm_bf16, 2048, gemm_bf16((const bfloat16 *)a, (const bfloat16 *)b, (float *)(c + 2048)))
MLAIE_ENTRY(fir_i16, 4096, fir_i16((const int16_t *)(a + 3072), (const int16_t *)(b + 6144), (int16_t *)(c + 4096)))
MLAIE_ENTRY(ew_i8, 6144, ew_i8(a + 3072, b + 6144, c + 6144))
#endif
