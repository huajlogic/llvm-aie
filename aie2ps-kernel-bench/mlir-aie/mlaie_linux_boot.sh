#!/usr/bin/env bash
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Linux boot set for the mlir-aie bench on a VEK385, booted over JTAG by mlaie_board.py --linux: no SD card, no
# u-boot, no rootfs. The A78 runs ATF, ATF enters the kernel, the kernel runs the static Linux loader as /init.
#
# usage: mlaie_linux_boot.sh --loader <linux mlaie_loader> --ve2-image <dir> --sdt <dir> --atf <dir> --out <dir>
#   --loader     mlaie_build_loader.sh --platform linux output
#   --ve2-image  the Versal Gen2 common Linux image (Vitis "ve2" common image: Image + rootfs.cpio[.gz]); its
#                kernel is used as is, the AI Engine driver xilinx-aie.ko is taken from its rootfs
#   --sdt        the board platform's system device tree (vek385_base: hw/sdt, system-top.dts)
#   --atf        an arm-trusted-firmware checkout with plat/amd/versal2 (github.com/Xilinx/arm-trusted-firmware,
#                xlnx_rebase_v2.12); built here as BL31 with the kernel as BL33 (one line patched: x0 = the DTB)
#   --aie-gen    the DT's xlnx,aie-gen in the kernel driver's numbering (default 3 = AIE2PS for the 6.6 xilinx-aie)
# Output dir: Image, mlaie.dtb (+ .dts), initramfs.cpio, bl31.elf, boot.env (load addresses).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
usage() { sed -n 5,17p "$0"; exit 2; }
loader= ve2= sdt= atf= out= aie_gen=3
while [ $# -gt 0 ]; do
    case "$1" in
    --loader) loader="$(realpath "$2")"; shift 2 ;;
    --ve2-image) ve2="$(realpath "$2")"; shift 2 ;;
    --sdt) sdt="$(realpath "$2")"; shift 2 ;;
    --atf) atf="$(realpath "$2")"; shift 2 ;;
    --out) out="$(realpath -m "$2")"; shift 2 ;;
    --aie-gen) aie_gen="$2"; shift 2 ;;
    *) usage ;;
    esac
done
[ -n "$loader" ] && [ -n "$ve2" ] && [ -n "$sdt" ] && [ -n "$atf" ] && [ -n "$out" ] || usage
[ -f "$ve2/Image" ] || { echo "mlaie_linux_boot.sh: no Image in $ve2" >&2; exit 2; }
[ -f "$sdt/system-top.dts" ] || { echo "mlaie_linux_boot.sh: no system-top.dts in $sdt" >&2; exit 2; }
[ -d "$atf/plat/amd/versal2" ] || { echo "mlaie_linux_boot.sh: no plat/amd/versal2 in $atf" >&2; exit 2; }
command -v lopper >/dev/null || PATH="${XILINX_VITIS:-}/bin:$PATH"
command -v lopper >/dev/null && command -v dtc >/dev/null ||
    { echo "mlaie_linux_boot.sh: lopper / dtc not found (\$XILINX_VITIS/bin)" >&2; exit 2; }

# Load addresses: the kernel at the 2 MB its Image header expects, DTB and initramfs above its ~40 MB footprint.
# DTB_ADDR is also compiled into BL31 (below).
IMAGE_ADDR=0x200000 DTB_ADDR=0x8000000 INITRD_ADDR=0x9000000
mkdir -p "$out"
log="$out/linux_boot.log"
: > "$log"
cp "$ve2/Image" "$out/Image"

# xilinx-aie.ko from the image's rootfs; it must match the kernel (same vermagic).
kver="$(strings "$out/Image" | sed -n 's/^Linux version \([^ ]*\) .*/\1/p' | head -1)"
ko="lib/modules/$kver/kernel/drivers/misc/xilinx-ai-engine/xilinx-aie.ko"
tmp="$out/rootfs_extract"
rm -rf "$tmp" && mkdir -p "$tmp"
if [ -f "$ve2/rootfs.cpio" ]; then cat "$ve2/rootfs.cpio"; else zcat "$ve2/rootfs.cpio.gz"; fi |
    (cd "$tmp" && cpio -idm --quiet "usr/$ko" "$ko" 2>/dev/null || true)
kofile="$(ls "$tmp/usr/$ko" "$tmp/$ko" 2>/dev/null | head -1 || true)"
[ -f "$kofile" ] || { echo "mlaie_linux_boot.sh: no $ko in the rootfs of $ve2 (kernel $kver)" >&2; exit 1; }
python3 "$here/mlaie_initramfs.py" "$out/initramfs.cpio" "$loader" "$kofile"
rm -rf "$tmp"
echo "[mlaie_linux_boot] kernel $kver, initramfs $(stat -c %s "$out/initramfs.cpio") B (/init + xilinx-aie.ko)"

# Device tree: lopper's Linux domain of the platform, reduced to what the bench needs (mlaie_linux_dt.py).
rm -rf "$out/sdt" "$out/lopper" && cp -r "$sdt" "$out/sdt" && mkdir -p "$out/lopper"
lops="$(dirname "$(readlink -f "$(command -v lopper)")")"
imux="$(find "$lops" "${XILINX_VITIS:-/nonexistent}/bin" -name lop-a78-imux.dts 2>/dev/null | head -1)"
(cd "$out/sdt" && lopper -f --enhanced -O "$out/lopper" ${imux:+-i "$imux"} system-top.dts "$out/lopper/linux.dts" \
    -- gen_domain_dts cortexa78_0 linux_dt) >> "$log" 2>&1 ||
    { tail -20 "$log"; echo "mlaie_linux_boot.sh: lopper failed ($log)" >&2; exit 1; }
python3 "$here/mlaie_linux_dt.py" "$out/lopper/linux.dts" "$out/mlaie.dts" \
    --initrd "$INITRD_ADDR" "$(stat -c %s "$out/initramfs.cpio")" --aie-gen "$aie_gen" --aie-npi 0xf6d50000
dtc -q -I dts -O dtb -o "$out/mlaie.dtb" "$out/mlaie.dts"
rm -rf "$out/sdt"
echo "[mlaie_linux_boot] mlaie.dtb ($(grep -c '{' "$out/mlaie.dts") nodes)"

# BL31: versal2, reset to BL31, the kernel preloaded at IMAGE_ADDR as BL33 with x0 = DTB_ADDR.
b="$out/atf"
rm -rf "$b" && cp -r "$atf" "$b"
sed -i "s|^\(\s*\)bl33_image_ep_info.pc = plat_get_ns_image_entrypoint();|&\n\1bl33_image_ep_info.args.arg0 = $DTB_ADDR; /* mlaie: x0 = the DTB */|" \
    "$b/plat/amd/versal2/bl31_setup.c"
grep -q "mlaie: x0" "$b/plat/amd/versal2/bl31_setup.c" ||
    { echo "mlaie_linux_boot.sh: could not patch bl31_setup.c (ATF version?)" >&2; exit 1; }
cc="$(command -v aarch64-none-elf-gcc || ls "${XILINX_VITIS:-}"/gnu/aarch64/lin/aarch64-none/bin/aarch64-none-elf-gcc)"
(cd "$b" && PATH="$(dirname "$cc"):$PATH" make -j16 PLAT=versal2 RESET_TO_BL31=1 CROSS_COMPILE=aarch64-none-elf- \
    PRELOADED_BL33_BASE=$IMAGE_ADDR bl31) >> "$log" 2>&1 ||
    { tail -20 "$log"; echo "mlaie_linux_boot.sh: ATF build failed ($log)" >&2; exit 1; }
cp "$b/build/versal2/release/bl31/bl31.elf" "$out/bl31.elf"
rm -rf "$b"
printf 'IMAGE_ADDR=%s\nDTB_ADDR=%s\nINITRD_ADDR=%s\n' $IMAGE_ADDR $DTB_ADDR $INITRD_ADDR > "$out/boot.env"
echo "[mlaie_linux_boot] $out: Image, mlaie.dtb, initramfs.cpio, bl31.elf, boot.env"
