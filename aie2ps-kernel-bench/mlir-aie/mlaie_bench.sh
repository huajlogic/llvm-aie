#!/usr/bin/env bash
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# The seven bench kernels through mlir-aie: each kernel becomes an mlir-aie design (one VE3858 core, operands in
# the core's memory, mlaie_design.py), built by aiecc with the llvm-aie under test as its Peano, then
#   1. static: the kernels in the linked core ELFs against expected.json (check_static.py),
#   2. loader: one A78 program (mlaie_host.cc on plain aie-rt, mlaie_build_loader.sh) that runs every core ELF on
#      one core and prints cycles per call + checksum -- baremetal, or Linux (--linux: the static loader becomes the
#      /init of a minimal initramfs booted by mlaie_linux_boot.sh's kernel / DTB / BL31),
#   3. board (optional): mlaie_board.py boots it on a farm VEK385 over JTAG, mlaie_report.py turns the console log
#      into the performance table.
#
# usage: mlaie_bench.sh [--out DIR] [--no-host] [--linux] [--run <mlaie_board.py args>...] <label>=<llvm-aie dir> ...
#   label nightly / patched: checked against that column of expected.json; any other label: counts only.
#   --run: e.g. --run --host <farm host> --pdi <boot PDI on that host> (mlaie_board.py adds --elf / --linux)
# Environment:
#   XILINX_VITIS    AIE API headers ($XILINX_VITIS/aietools/include), cross compilers, lopper
#   MLIR_AIE_PYTHON python that imports mlir-aie (pip install mlir_aie, Python >= 3.11); default python3
#   MLIR_AIE_AIECC  aiecc of that install; default: aiecc next to MLIR_AIE_PYTHON
#   AIE_RT          aie-rt checkout (github.com/Xilinx/aie-rt) for the loader; unset: static only
#   MLAIE_BSP       baremetal: A78 standalone BSP dir (include/, lib/, lscript.ld beside it)
#   MLAIE_VE2_IMAGE, MLAIE_SDT, MLAIE_ATF   --linux: see mlaie_linux_boot.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mmcore="$(dirname "$here")"
usage() { sed -n 5,25p "$0"; exit 2; }

out="$PWD/mlaie_out"
host=1
linux=0
run_args=()
comps=()
while [ $# -gt 0 ]; do
    case "$1" in
    --out) out="$(realpath -m "$2")"; shift 2 ;;
    --no-host) host=0; shift ;;
    --linux) linux=1; shift ;;
    --run) shift; while [ $# -gt 0 ] && [[ "$1" != *=* ]]; do run_args+=("$1"); shift; done ;;
    -h|--help) usage ;;
    *=*) comps+=("$1"); shift ;;
    *) usage ;;
    esac
done
[ ${#comps[@]} -ge 1 ] || usage
[ -n "${XILINX_VITIS:-}" ] || { echo "mlaie_bench.sh: XILINX_VITIS is not set (AIE API headers)" >&2; exit 2; }
py="${MLIR_AIE_PYTHON:-python3}"
aiecc="${MLIR_AIE_AIECC:-$(dirname "$(command -v "$py")")/aiecc}"
"$py" -c "import aie.dialects.aie" 2>/dev/null || { echo "mlaie_bench.sh: $py cannot import mlir-aie" >&2; exit 2; }
[ -x "$aiecc" ] || { echo "mlaie_bench.sh: no aiecc at $aiecc (set MLIR_AIE_AIECC)" >&2; exit 2; }

REPS=4
MM_KERNELS=(mm_i8_2x2 mm_i8_2x4 mm_i8_2x4_unrolled)
KM_KERNELS=(gemm_i16 gemm_bf16 fir_i16 ew_i8)
mkdir -p "$out"
runs=()
rc=0
for c in "${comps[@]}"; do
    label="${c%%=*}"
    llvm="$(realpath "${c#*=}")"
    [ -x "$llvm/bin/clang++" ] || { echo "mlaie_bench.sh: no $llvm/bin/clang++" >&2; exit 2; }
    d="$out/$label"
    rm -rf "$d"
    mkdir -p "$d"
    echo "[$label] $llvm: $("$llvm/bin/clang++" --version | head -1)"
    # The kernels compile exactly as build.sh compiles them; -fstack-size-section lets aiecc check the stack.
    for g in MM KMORE; do
        "$llvm/bin/clang++" -O2 -std=c++20 --target=aie2ps-none-unknown-elf -DNDEBUG -fstack-size-section \
            -Wno-explicit-specialization-storage-class -I"$XILINX_VITIS/aietools/include" -DMLAIE_REPS=$REPS \
            -DMLAIE_GROUP_$g -c "$here/mlaie_core.cc" -o "$d/core_$g.o"
    done
    : > "$d/elfs.lst"
    for k in "${MM_KERNELS[@]}" "${KM_KERNELS[@]}"; do
        g=KMORE
        [[ " ${MM_KERNELS[*]} " == *" $k "* ]] && g=MM
        "$py" "$here/mlaie_design.py" "$k" "$d/core_$g.o" > "$d/$k.mlir"
        (cd "$d" && "$aiecc" --peano="$llvm" --no-progress --get-core-elfs --output-dir="$d/$k" "$d/$k.mlir" \
            > "$d/$k.aiecc.log" 2>&1) || { cat "$d/$k.aiecc.log"; exit 1; }
        elf="$(ls "$d/$k"/elfs_*/*.elf | head -1)"
        cp "$elf" "$d/$k.elf"
        "$llvm/bin/llvm-objdump" -d --no-show-raw-insn "$d/$k.elf" >> "$d/elfs.lst"
        runs+=("$label:$k:$d/$k.elf")
    done
    echo "[$label] 7 core ELFs in $d (mlir-aie $("$py" -c 'import importlib.metadata as m; print(m.version("mlir_aie"))'))"
    case "$label" in
    nightly|patched) python3 "$mmcore/check_static.py" "$d/elfs.lst" --expect "$label" || rc=1 ;;
    *) python3 "$mmcore/lstcount.py" "$d/elfs.lst" | grep -E "^  (mm_i8|gemm_|fir_|ew_)" ;;
    esac
done

if [ $host = 1 ] && [ -z "${AIE_RT:-}" ]; then
    echo "mlaie_bench.sh: AIE_RT (aie-rt checkout) not set: static only, no loader"
    host=0
fi
[ $host = 1 ] || { echo "mlaie_bench.sh: static $([ $rc = 0 ] && echo PASS || echo FAIL)"; exit $rc; }

# The loader: plain aie-rt + the core ELFs (mlaie_elfs.h).
hw="$out/loader"
mkdir -p "$hw"
python3 "$here/mlaie_mkhost.py" "$hw/mlaie_elfs.h" $REPS "${runs[@]}"
if [ $linux = 1 ]; then
    bash "$here/mlaie_build_loader.sh" --platform linux --aie-rt "$AIE_RT" --elfs "$hw/mlaie_elfs.h" --out "$hw"
    bash "$here/mlaie_linux_boot.sh" --loader "$hw/mlaie_loader" --ve2-image "${MLAIE_VE2_IMAGE:?}" \
        --sdt "${MLAIE_SDT:?}" --atf "${MLAIE_ATF:?}" --out "$out/linux"
    target=(--linux "$out/linux")
else
    bash "$here/mlaie_build_loader.sh" --platform baremetal --aie-rt "$AIE_RT" --elfs "$hw/mlaie_elfs.h" \
        --out "$hw" --bsp "${MLAIE_BSP:?MLAIE_BSP (A78 standalone BSP) is needed for the baremetal loader}"
    target=(--elf "$hw/mlaie_loader")
fi

if [ ${#run_args[@]} -gt 0 ]; then
    python3 "$here/mlaie_board.py" "${run_args[@]}" "${target[@]}" > "$out/board.log" 2>&1 || true
    python3 "$here/mlaie_report.py" "$out/board.log" --expect || rc=1
else
    echo "board: python3 $here/mlaie_board.py --host <farm host> --pdi <PDI> ${target[*]} > board.log; mlaie_report.py board.log"
fi
exit $rc
