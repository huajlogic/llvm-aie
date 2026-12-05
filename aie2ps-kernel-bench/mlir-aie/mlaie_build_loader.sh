#!/usr/bin/env bash
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Build the mlir-aie bench loader (mlaie_host.cc) with plain aie-rt: aie-rt's baremetal backend is compiled from its
# source, then linked with the loader and the generated mlaie_elfs.h (the core ELFs it runs).
#
# usage: mlaie_build_loader.sh --aie-rt <aie-rt checkout> --elfs <mlaie_elfs.h> --out <dir>
#                              --bsp <A78 standalone BSP dir> [--ldscript <file>]
#   aarch64-none-elf-gcc + an A78 standalone BSP (Vitis: a standalone domain on cortexa78_0 of the board's XSA; the
#   dir holding include/ and lib/). The ELF runs from JTAG (mlaie_board.py) or any A78 loader.
# Output: <out>/mlaie_loader (the executable), <out>/build.log.
# Toolchain: the cross compiler ships with Vitis ($XILINX_VITIS/gnu/aarch64/lin/aarch64-none/bin); it is looked up
# on PATH first, then there.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
usage() { sed -n 5,14p "$0"; exit 2; }
aiert= elfs= out= bsp= ldscript=
while [ $# -gt 0 ]; do
    case "$1" in
    --aie-rt) aiert="$(realpath "$2")"; shift 2 ;;
    --elfs) elfs="$(realpath "$2")"; shift 2 ;;
    --out) out="$(realpath -m "$2")"; shift 2 ;;
    --bsp) bsp="$(realpath "$2")"; shift 2 ;;
    --ldscript) ldscript="$(realpath "$2")"; shift 2 ;;
    *) usage ;;
    esac
done
[ -n "$aiert" ] && [ -n "$elfs" ] && [ -n "$out" ] || usage
src="$aiert/driver/src"
[ -f "$src/xaiengine.h" ] || { echo "mlaie_build_loader.sh: no aie-rt at $aiert (driver/src/xaiengine.h)" >&2; exit 2; }

tool() { # tool <triple-prefix> <name>: on PATH, else in Vitis
    local t="$1$2" d
    command -v "$t" >/dev/null 2>&1 && { command -v "$t"; return; }
    for d in "${XILINX_VITIS:-}"/gnu/aarch64/lin/*/bin; do
        [ -x "$d/$t" ] && { echo "$d/$t"; return; }
    done
    echo "mlaie_build_loader.sh: $t not found (PATH, \$XILINX_VITIS/gnu/aarch64/lin/*/bin)" >&2
    exit 2
}

[ -n "$bsp" ] && [ -d "$bsp/include" ] && [ -d "$bsp/lib" ] ||
    { echo "mlaie_build_loader.sh: --bsp <dir with include/ and lib/> is required" >&2; exit 2; }
if [ -z "$ldscript" ]; then
    for f in "$bsp/lscript.ld" "$bsp/../lscript.ld"; do [ -f "$f" ] && ldscript="$(realpath "$f")" && break; done
fi
[ -f "$ldscript" ] || { echo "mlaie_build_loader.sh: no lscript.ld beside the BSP (--ldscript)" >&2; exit 2; }
CC="$(tool aarch64-none-elf- gcc)" CXX="$(tool aarch64-none-elf- g++)" AR="$(tool aarch64-none-elf- ar)"
BACKEND=__AIEBAREMETAL__
ARCH_FLAGS="-mcpu=cortex-a78 -I$bsp/include"

mkdir -p "$out"
log="$out/build.log"
: > "$log"
# aie-rt: a clean copy of driver/src (the checkout may hold objects of another build), its headers flattened into
# inc/xaiengine/ as aie-rt's own `make include` lays them out.
rt="$out/aie-rt"
rm -rf "$rt" "$out/inc"
mkdir -p "$rt" "$out/inc/xaiengine"
(cd "$src" && find . \( -name '*.o' -o -name '*.a' -o -name '*.so*' \) -prune -o -type f -print |
    cpio -pdm --quiet "$rt")
find "$rt" -path "$rt/liburing" -prune -o -name '*.h' -print | xargs cp -t "$out/inc/xaiengine"
cp "$rt/xaiengine.h" "$out/inc/"
incs=(-I"$out/inc" -I"$out/inc/xaiengine")
echo "[mlaie_build_loader] aie-rt (baremetal) from $aiert"
objs=()
while IFS= read -r c; do
    o="$out/obj/${c#"$rt"/}"
    o="${o%.c}.o"
    mkdir -p "$(dirname "$o")"
    objs+=("$o")
    echo "$CC -c $c" >> "$log"
    "$CC" -O2 -std=gnu11 -w -D$BACKEND $ARCH_FLAGS "${incs[@]}" -c "$c" -o "$o" >> "$log" 2>&1 &
    [ "$(jobs -r | wc -l)" -ge 16 ] && wait -n
done < <(find "$rt" -path "$rt/liburing" -prune -o -name '*.c' -print | sort)
wait || true
for o in "${objs[@]}"; do [ -f "$o" ] || { tail -30 "$log"; echo "mlaie_build_loader.sh: aie-rt compile failed ($log)" >&2; exit 1; }; done
rm -f "$out/libxaiengine.a"
"$AR" rcs "$out/libxaiengine.a" "${objs[@]}"

echo "[mlaie_build_loader] loader with $(grep -c '^ *{"' "$elfs" || true) core ELF(s)"
[ "$elfs" -ef "$out/mlaie_elfs.h" ] || cp "$elfs" "$out/mlaie_elfs.h"
"$CXX" -O2 -std=gnu++17 -D$BACKEND $ARCH_FLAGS "${incs[@]}" -I"$out" -c "$here/mlaie_host.cc" -o "$out/mlaie_host.o" \
    >> "$log" 2>&1 || { tail -30 "$log"; exit 1; }
"$CXX" -O2 -o "$out/mlaie_loader" "$out/mlaie_host.o" --specs=nosys.specs -Wl,--defsym,end=__bss_end__ \
    -Wl,-T,"$ldscript" -L"$out" -L"$bsp/lib" \
    -Wl,--start-group,-lxaiengine,-lxil,-lxiltimer,-lxilstandalone,-lgcc,-lc,-lstdc++,-lm,--end-group >> "$log" 2>&1 ||
    { tail -30 "$log"; echo "mlaie_build_loader.sh: link failed ($log)" >&2; exit 1; }
echo "[mlaie_build_loader] $out/mlaie_loader"
