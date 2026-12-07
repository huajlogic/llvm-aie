# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Write a minimal initramfs (cpio "newc", uncompressed) for the mlir-aie bench: /init = the static Linux loader,
/xilinx-aie.ko, and /dev/console (the kernel opens it for init's stdout before init runs). No root needed: the
device node is written as a cpio entry, not created on this machine.

usage: mlaie_initramfs.py <out.cpio> <loader> <xilinx-aie.ko>
"""
import sys
import time


def entry(name, mode, data=b"", rdev=(0, 0)):
    now = int(time.time())
    fields = [0, mode, 0, 0, 1, now, len(data), 0, 0, rdev[0], rdev[1], len(name) + 1, 0]
    hdr = b"070701" + b"".join(b"%08X" % f for f in fields)
    out = hdr + name.encode() + b"\0"
    out += b"\0" * (-len(out) % 4) + data
    return out + b"\0" * (-len(out) % 4)


def main():
    out, loader, ko = sys.argv[1:4]
    blob = entry("dev", 0o040755) + entry("dev/console", 0o020600, rdev=(5, 1))
    blob += entry("init", 0o100755, open(loader, "rb").read())
    blob += entry("xilinx-aie.ko", 0o100644, open(ko, "rb").read())
    blob += entry("TRAILER!!!", 0)
    open(out, "wb").write(blob + b"\0" * (-len(blob) % 512))


if __name__ == "__main__":
    main()
