// Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0
//
// The kernel as its own translation unit, as an mlir-aie / Peano flow compiles it
// (clang++ -c --target=aie2ps-none-unknown-elf mm_i8.cc -> mm_i8.o). See build.sh.
#include "mm_i8.h"
