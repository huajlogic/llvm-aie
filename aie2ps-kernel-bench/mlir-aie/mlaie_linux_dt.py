# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Minimal Linux device tree for the mlir-aie bench on a VEK385, from the board's lopper output.

lopper (`gen_domain_dts cortexa78_0 linux_dt` on the platform's system device tree) describes the whole platform:
PL IPs, three DDR regions, every PS peripheral, clocks and power domains through SCMI. The bench boots Linux on
whatever PDI the board runs, with a BL31 built from source, so this keeps only what the kernel and the AI Engine
driver need and nothing that could probe absent hardware or firmware:

  cpus, psci, the versal2 firmware node (EEMI: xilinx-aie asks the PLM for column reset / clocks through it), timer,
  pmu, the GIC, UART0 (the A78 console), fixed clocks, DDR_LOW0 (2 GB: every VEK385 PDI has it), and the AI Engine
  with its aperture (the node xilinx-aie binds a partition to).

SCMI is removed: an upstream BL31 serves it only in its no-PM build (`TFA_NO_PM=1`, own SMC id and shared memory),
and a kernel whose SCMI probe fails oopses before init. UART0 gets a fixed clock at its `xlnx,clock-freq`; every
other reference to the SCMI clocks, power domains and resets is dropped.

The AI Engine node's `xlnx,aie-gen` is the kernel driver's numbering, which is not aie-rt's: the xilinx-aie of the
6.6 VE2 common image takes 1 AIE, 2 AIE-ML, 3 AIE2PS ("Invalid device generation" otherwise), a platform DT for a
newer driver writes 5 for AIE2PS. --aie-gen sets it; the row properties that driver reads are added when missing.
That driver also maps the AI Engine NPI registers (column clocks, protected registers) from an `aie_npi` child of
the ai-engine node, which lopper does not write; without it every column-clock / teardown request oopses in
aie_npi_set_protected_register. --aie-npi adds it (the VEK385's: 0xf6d50000, as aie-rt's baremetal backend uses).

usage: mlaie_linux_dt.py <lopper linux.dts> <out.dts> --initrd <addr> <size> [--aie-gen N] [--aie-npi ADDR]
                         [--bootargs "..."]
"""
import argparse
import re
import sys

KEEP_TOP = ("cpus", "firmware", "pmu", "timer", "axi", "amba_pl", "chosen", "aliases", "memory@00000000")
KEEP_FIRMWARE = ("psci", "versal2-firmware")
KEEP_AXI = ("interrupt-controller", "serial@f1920000")
KEEP_PL = ("ai-engine",)
SCMI_LABELS = ("scmi_clk", "scmi_devpd", "scmi_reset", "scmi_buf", "scmi")


def blocks(text):
    """Top-level child nodes of a node body: [(header line, start, end)] with text[start:end] the whole node."""
    out, depth, start, header = [], 0, None, None
    i = 0
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if depth == 0 and s.endswith("{"):
            start, header = i, s
        depth += s.count("{") - s.count("}")
        i += len(line)
        if start is not None and depth == 0:
            out.append((header, start, i))
            start = None
    return out


def node_name(header):
    h = header.rstrip("{").strip()
    return h.split(":", 1)[1].strip() if ":" in h and not h.startswith("/") else h


def inner(node_text):
    a, b = node_text.index("{") + 1, node_text.rindex("}")
    return node_text[:a], node_text[a:b], node_text[b:]


def keep_children(node, keep):
    """The node with only the child nodes whose name starts with one of `keep` (properties are kept)."""
    h, body, t = inner(node)
    parts, last = [], 0
    for header, s, e in blocks(body):
        parts.append(body[last:s])
        if any(node_name(header).startswith(k) for k in keep):
            parts.append(body[s:e])
        last = e
    parts.append(body[last:])
    return h + "".join(parts) + t


def drop_scmi_refs(text):
    """Remove every property that points at an SCMI node (clocks, power domains, resets, opp tables using them)."""
    pat = "|".join(SCMI_LABELS)
    return re.sub(rf"\n[ \t]*[\w,#-]+ = <&({pat})\b[^;]*;", "", text)


def uart_fixed_clock(serial):
    """UART0 on a fixed clock at its own frequency: the pl011 driver needs uartclk + apb_pclk."""
    m = re.search(r"xlnx,clock-freq = <(0x[0-9a-f]+|\d+)>;", serial)
    if not m:
        sys.exit("serial@f1920000 has no xlnx,clock-freq")
    hz = int(m.group(1), 0)
    clk = (f"\n\t\tmlaie_uart_clk: mlaie-uart-clk {{\n\t\t\tcompatible = \"fixed-clock\";\n"
           f"\t\t\t#clock-cells = <0x0>;\n\t\t\tclock-frequency = <{hz}>;\n\t\t}};\n")
    serial = re.sub(r"\n[ \t]*clocks = <[^;]*;", "\n\t\t\tclocks = <&mlaie_uart_clk>, <&mlaie_uart_clk>;", serial)
    return clk, serial


def aie_props(node, gen):
    """AIE2PS rows (shim 0, memory tiles 1-2, cores 3-6) as <start count> pairs, and the driver's generation."""
    if gen is not None:
        node = re.sub(r"xlnx,aie-gen = [^;]*;", f"xlnx,aie-gen = [{gen:02x}];", node)
    m = re.search(r"\n([ \t]*)xlnx,aie-gen = [^;]*;", node)
    if not m:
        sys.exit("the ai-engine node has no xlnx,aie-gen")
    add = "".join(f"\n{m.group(1)}{p} = /bits/ 8 <{v}>;" for p, v in
                  (("xlnx,shim-rows", "0x00 0x01"), ("xlnx,mem-rows", "0x01 0x02"), ("xlnx,core-rows", "0x03 0x04"))
                  if p + " =" not in node)
    return node[:m.end()] + add + node[m.end():]


def add_npi(node, addr):
    """An aie_npi child (4 KB of NPI registers) as the last child of the ai-engine node."""
    m = re.search(r"\n([ \t]*)[\w-]*:? ?aie_aperture@", node)
    ind = m.group(1) if m else "\t\t\t"
    child = (f"\n{ind}aie_npi@{addr:x} {{\n{ind}\t#address-cells = <0x2>;\n{ind}\t#size-cells = <0x2>;\n"
             f"{ind}\treg = <0x{addr >> 32:x} 0x{addr & 0xffffffff:x} 0x0 0x1000>;\n{ind}}};\n")
    return insert_before_close(node, child)


def insert_before_close(node, child):
    """Insert `child` just before the closing brace of the ai-engine node inside the amba_pl node text."""
    m = re.search(r"[\w-]+: ai-engine@[0-9a-f]+ \{", node)
    depth, i = 0, m.end() - 1
    while True:
        depth += (node[i] == "{") - (node[i] == "}")
        if depth == 0:
            break
        i += 1
    close = node.rindex("\n", 0, i)
    return node[:close] + child.rstrip("\n") + node[close:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dts")
    ap.add_argument("out")
    ap.add_argument("--initrd", nargs=2, required=True, metavar=("ADDR", "SIZE"))
    ap.add_argument("--aie-gen", type=int, help="xlnx,aie-gen for the kernel's xilinx-aie (3 = AIE2PS in 6.6)")
    ap.add_argument("--aie-npi", help="AI Engine NPI base for an aie_npi child node (added when missing)")
    ap.add_argument("--bootargs", default="console=ttyAMA0,115200 earlycon=pl011,mmio32,0xf1920000 rdinit=/init "
                    "maxcpus=1 clk_ignore_unused")
    a = ap.parse_args()
    text = open(a.dts).read()
    root = re.search(r"^/ \{", text, re.M)
    if not root:
        sys.exit(f"{a.dts}: no root node")
    head, body = text[:root.start()], text[root.start():]
    root_end = blocks(body)[0][2]
    rh, rb, rt = inner(body[:root_end])

    parts, last, extra = [], 0, ""
    for header, s, e in blocks(rb):
        name = node_name(header)
        node = rb[s:e]
        parts.append(rb[last:s])
        last = e
        fixed_clock = '"fixed-clock"' in node and node.count("{") == 1
        if not (fixed_clock or any(name.startswith(k) for k in KEEP_TOP)):
            continue
        if name == "firmware":
            node = keep_children(node, KEEP_FIRMWARE)
        elif name == "axi":
            node = keep_children(node, KEEP_AXI)
            m = re.search(r"\n[ \t]*serial0: serial@f1920000 \{.*?\n[ \t]*\};", node, re.S)
            if not m:
                sys.exit(f"{a.dts}: no serial@f1920000 (UART0) under /axi")
            extra, serial = uart_fixed_clock(m.group(0))
            node = node[:m.start()] + serial + node[m.end():]
        elif name == "amba_pl":
            node = keep_children(node, KEEP_PL)
            if "aie_aperture@" not in node:
                sys.exit(f"{a.dts}: the ai-engine node has no aie_aperture child (xilinx-aie needs one)")
            node = aie_props(node, a.aie_gen)
            if a.aie_npi and "aie_npi@" not in node:
                node = add_npi(node, int(a.aie_npi, 0))
        elif name.startswith("memory@00000000"):
            node = re.sub(r"reg = <[^>]*>;", "reg = <0x0 0x0 0x0 0x80000000>;", node)
        elif name == "aliases":
            node = node[:node.index("{") + 1] + '\n\t\tserial0 = "/axi/serial@f1920000";\n\t};\n'
        elif name == "chosen":
            start, size = int(a.initrd[0], 0), int(a.initrd[1], 0)
            node = (node[:node.index("{") + 1] + f'\n\t\tbootargs = "{a.bootargs}";\n'
                    '\t\tstdout-path = "serial0:115200n8";\n'
                    f"\t\tlinux,initrd-start = <0x0 0x{start:x}>;\n"
                    f"\t\tlinux,initrd-end = <0x0 0x{start + size:x}>;\n\t}};\n")
        parts.append(node)
    parts.append(rb[last:])
    out = head + rh + "".join(parts) + extra + rt + body[root_end:]  # a node after the root properties
    open(a.out, "w").write(drop_scmi_refs(out))


if __name__ == "__main__":
    main()
