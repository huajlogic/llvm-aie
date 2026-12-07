# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run the mlir-aie bench loader on a systest-farm VEK385 over JTAG and print the board console.

Two modes, one sequence: power cycle, PMC system reset, `device program <pdi>`, start the A78 system counter (a
VEK385 PDI boot leaves it off), reset A78 #0.0, then

  baremetal  --elf mlaie_loader            dow the loader, con
  linux      --linux <mlaie_linux_boot.sh output dir>
                                          dow -data the kernel Image, the DTB and the initramfs at the addresses in
                                          its boot.env, dow the BL31 (ATF) ELF, con: ATF enters the kernel at EL2 with
                                          x0 = the DTB, the kernel runs the loader as /init.

The console (systest-client `connect <com>` on a second ssh session) is printed until `MLAIE END` (or a kernel
panic / the timeout). Exit 0 when the console says `MLAIE END PASS`.

usage: mlaie_board.py --host <farm host> --pdi <boot image> [--pdi ...] (--elf F | --linux DIR)
                      [--console com3] [--timeout S] [--vitis-settings settings64.sh] [--remote-dir D]
The farm host's systest-client must be bound to the board, and its hw_server must be up (3121). The ELF / boot set
is copied to --remote-dir on the farm host (scp); the PDI paths and the Vitis settings are read there as given.
"""
import argparse
import os
import subprocess
import sys
import time

import pexpect

_seq = [0]


def xsdb(child, cmd, timeout=60):
    """One xsdb command, completed by its own token (the echoed command line cannot match it)."""
    _seq[0] += 1
    n = _seq[0]
    child.sendline(f'if {{[catch {{{cmd}}} e]}} {{puts "@@ERR_[expr {{{n - 1}+1}}]@@ $e"}} '
                   f'else {{puts "@@OK_[expr {{{n - 1}+1}}]@@"}}')
    i = child.expect([f"@@OK_{n}@@", f"@@ERR_{n}@@", "PLM stalled"], timeout=timeout)
    if i != 0:
        raise RuntimeError(f"xsdb `{cmd}` failed")


def systest(host, x11=False):
    child = pexpect.spawn(f"ssh {'-X ' if x11 else ''}{host}", encoding="utf-8", codec_errors="replace", timeout=60)
    child.logfile_read = sys.stdout
    child.expect([r"\$\s*$", r"#\s*$", r">\s*$"])
    child.sendline("/opt/systest/common/bin/systest-client")
    child.expect(r"Systest[#>]")
    return child


def boot(a):
    c = systest(a.host, x11=True)
    for cmd in ("power 0", "power 1"):
        c.sendline(cmd)
        c.expect(r"Systest[#>]")
        time.sleep(3)
    c.sendline(f"source {a.vitis_settings}")
    c.expect(r"Systest[#>]", timeout=60)
    c.sendline("xsdb")
    c.expect(r"xsdb%", timeout=120)
    xsdb(c, f"connect -url TCP:{a.host}:3121")
    xsdb(c, 'targets -set -nocase -filter {name =~ "PMC"}')
    xsdb(c, "rst -system")
    time.sleep(2)
    xsdb(c, "targets 1")
    for pdi in a.pdi:
        xsdb(c, f"device program {pdi}", 300)
    time.sleep(15)  # let the PLM finish the boot
    xsdb(c, 'targets -set -nocase -filter {name =~ "Versal*"}')
    xsdb(c, "mwr -force 0xec920020 99999001")  # SCNTRS base frequency
    xsdb(c, "mwr -force 0xec920000 1")  # SCNTRS enable: the A78 generic timer counts from here on
    xsdb(c, 'targets -set -nocase -filter {name =~ "*A78*#0.0*"}')
    xsdb(c, "rst -processor")
    return c


def stage(a, files):
    """Copy the files to the farm host (its xsdb reads them there): {local path: remote path}."""
    d = subprocess.run(["ssh", a.host, f"mkdir -p {a.remote_dir} && cd {a.remote_dir} && pwd"], check=True,
                       capture_output=True, text=True).stdout.strip().splitlines()[-1]
    subprocess.run(["scp", "-q", *files, f"{a.host}:{d}/"], check=True)
    return {f: f"{d}/{os.path.basename(f)}" for f in files}


def load(c, a):
    if a.elf:
        r = stage(a, [a.elf])
        xsdb(c, f"dow -force {r[a.elf]}", 900)
    else:
        env = dict(line.strip().split("=", 1) for line in open(os.path.join(a.linux, "boot.env")) if "=" in line)
        parts = [(os.path.join(a.linux, n), env[k]) for n, k in
                 (("Image", "IMAGE_ADDR"), ("mlaie.dtb", "DTB_ADDR"), ("initramfs.cpio", "INITRD_ADDR"))]
        bl31 = os.path.join(a.linux, "bl31.elf")
        r = stage(a, [p for p, _ in parts] + [bl31])
        for path, addr in parts:
            t0 = time.time()
            xsdb(c, f"dow -data {r[path]} {addr}", 1800)
            print(f"\n[mlaie_board] {os.path.basename(path)} at {addr} in {time.time() - t0:.0f} s", flush=True)
        xsdb(c, f"dow -force {r[bl31]}", 300)
    xsdb(c, "con")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--pdi", action="append", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--elf")
    g.add_argument("--linux")
    ap.add_argument("--console", default="com3")
    ap.add_argument("--remote-dir", default="mlaie_board", help="staging dir on the farm host (relative to $HOME)")
    ap.add_argument("--timeout", type=int, default=600, help="seconds of console after con")
    ap.add_argument("--vitis-settings", default=os.path.join(os.environ.get("XILINX_VITIS", ""), "settings64.sh"))
    a = ap.parse_args()

    c = boot(a)
    con = systest(a.host)
    con.sendline(f"connect {a.console}")
    con.expect(rf"Connecting to device {a.console}.*escape")
    load(c, a)
    print("\n[mlaie_board] running; console follows", flush=True)
    i = con.expect([r"MLAIE END (PASS|FAIL)", r"Kernel panic", pexpect.TIMEOUT], timeout=a.timeout)
    status = con.match.group(1) if i == 0 else ("kernel panic" if i == 1 else "timeout")
    try:  # the rest of the line / panic trace
        con.expect(pexpect.TIMEOUT, timeout=5)
    except pexpect.EOF:
        pass
    for p in (con, c):
        p.close(force=True)
    print(f"\n[mlaie_board] {status}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
