# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""mlir-aie design of one bench kernel: one core of a VE3858 (VEK385, AIE2PS), no DMA, no locks.

The core owns four buffers in its own data memory -- a (6144 B), b (12288 B), c (8192 B) and res (8 x int32) --
and its body makes one call, mlaie_<kernel>(a, b, c, res), the entry of mlaie_core.cc linked from the object the
caller compiled with the llvm-aie under test. That entry fills the inputs, times MLAIE_REPS calls of the kernel
and writes cycles + checksum into res; the core then halts (done), so a host only has to load the ELF, enable the
core, wait for done and read res.

usage: mlaie_design.py <kernel> <object> [--col C] [--row R]  -> MLIR on stdout
"""
import argparse

import numpy as np
from aie.dialects.aie import AIEDevice, Core, Device, buffer, end, external_func, tile
from aie.extras.context import mlir_mod_ctx
from aie.ir import Block, InsertionPoint

KERNELS = ("mm_i8_2x2", "mm_i8_2x4", "mm_i8_2x4_unrolled", "gemm_i16", "gemm_bf16", "fir_i16", "ew_i8")
SIZES = {"a": 6144, "b": 12288, "c": 8192}
RES_WORDS = 8
# The nightly compiler spills mm_i8_2x4_unrolled through the stack (aiecc measures 4.5 KB); 8 KB fits every build
# and, with the three operand buffers (26.6 KB), the core's 64 KB.
STACK = 8192


def emit(kernel, obj, col, row):
    i8 = lambda n: np.ndarray[(n,), np.dtype[np.int8]]
    res_ty = np.ndarray[(RES_WORDS,), np.dtype[np.int32]]
    with mlir_mod_ctx() as ctx:
        dev = Device(AIEDevice.xcve3858)
        with InsertionPoint(Block.create_at_start(dev.body_region)):
            entry = external_func(
                f"mlaie_{kernel}",
                inputs=[i8(SIZES["a"]), i8(SIZES["b"]), i8(SIZES["c"]), res_ty],
                link_with=obj,
            )
            t = tile(col, row)
            bufs = [buffer(t, i8(SIZES[n]), name=n) for n in ("a", "b", "c")]
            res = buffer(t, res_ty, name="res")
            core = Core(t, stack_size=STACK)
            with InsertionPoint(Block.create_at_start(core.body)):
                entry(*bufs, res)
                end()
            end()
        assert ctx.module.operation.verify()
        return str(ctx.module)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kernel", choices=KERNELS)
    ap.add_argument("object")
    ap.add_argument("--col", type=int, default=1)
    ap.add_argument("--row", type=int, default=3)
    a = ap.parse_args()
    print(emit(a.kernel, a.object, a.col, a.row))


if __name__ == "__main__":
    main()
