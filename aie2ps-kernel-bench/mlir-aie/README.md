<!-- Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
     SPDX-License-Identifier: Apache-2.0 -->

# The seven bench kernels through mlir-aie

The same seven kernels as the parent directory (`mm_i8.h`, `kmore.h`), built and measured with
[mlir-aie](https://github.com/Xilinx/mlir-aie) instead of aiehlc: each kernel becomes an mlir-aie design for one
core of the VE3858 (the VEK385's AIE2PS device), `aiecc` builds it with the llvm-aie under test as its Peano, and
one A78 loader on plain [aie-rt](https://github.com/Xilinx/aie-rt) runs every core ELF on a VEK385 and prints the
cycles per call -- baremetal, or under Linux through the kernel's AI Engine driver. Nothing here uses aiehlc's
runtime or scripts; the comparison columns only read aiehlc's numbers from `../expected.json`.

```bash
pip install mlir_aie -f https://github.com/Xilinx/mlir-aie/releases/expanded_assets/latest-wheels-5   # Python >= 3.11
export XILINX_VITIS=/path/Vitis MLIR_AIE_PYTHON=/path/venv/bin/python
export AIE_RT=/path/aie-rt                      # the loader's driver, built from source for the A78

# static only (no loader, no board), ~1 min:
./mlaie_bench.sh --no-host nightly=<llvm-aie nightly> patched=<llvm-aie with 0001-0003>

# baremetal: + an A78 standalone BSP (Vitis standalone domain on cortexa78_0 of the board's XSA)
MLAIE_BSP=/path/bsp ./mlaie_bench.sh --run --host <farm host> --pdi <boot PDI on that host> \
    nightly=<llvm-aie nightly> patched=<llvm-aie with 0001-0003>

# Linux: + the Versal Gen2 common Linux image, the platform's system device tree, an ATF checkout
MLAIE_VE2_IMAGE=/path/amd-ve2 MLAIE_SDT=/path/vek385_base/hw/sdt MLAIE_ATF=/path/arm-trusted-firmware \
    ./mlaie_bench.sh --linux --run --host <farm host> --pdi <boot PDI on that host> nightly=<...> patched=<...>
```

Exit 0 = PASS. A label `nightly` / `patched` is checked against that column of `../expected.json`; any other label
only prints its counts and cycles. Without `--run` the bench stops after the loader and prints the board command.

## How it works

| file | what |
|---|---|
| `mlaie_core.cc` | the core side: `mlaie_<kernel>(a, b, c, res)` fills a / b with exactly the bytes the aiehlc board benches use (`mmcore_host.h` / `kbench_host.h`: same generator, same packing), calls the kernel 4 times, times each call with the core cycle counter and writes cycles + output checksum into `res`; compiled with the flags of `../build.sh` |
| `mlaie_design.py` | the mlir-aie design (Python bindings, `aie` dialect): device `xcve3858`, one core tile, buffers a (6144 B), b (12288 B), c (8192 B), res in the core's own memory, an 8 KB stack, a core body that makes one `func.call` to the entry (`external_func(..., link_with=<object>)`). No DMA, no locks, no routes |
| `mlaie_bench.sh` | per compiler: two objects (`-DMLAIE_GROUP_MM` / `_KMORE`), 7 designs, `aiecc --peano=<llvm-aie> --get-core-elfs`; static check of the linked ELFs (`../check_static.py`); the loader; with `--run` the board run and the report |
| `mlaie_host.cc` | the loader, aie-rt only: one partition (4 columns at column 3), per ELF reset the core, `XAie_LoadElfMem`, enable, wait for done, read `res`; one `MLAIE <label> <kernel> ... CYC .. SUM ..` line each. Linux: aie-rt's Linux backend (`/dev/aie0`); as PID 1 it mounts devtmpfs / proc / sysfs, loads `/xilinx-aie.ko` and halts at the end |
| `mlaie_mkhost.py` | `mlaie_elfs.h` for the loader: the ELF bytes and the offset of `res` (from the ELF symbol table) |
| `mlaie_build_loader.sh` | aie-rt compiled from its source for the platform (baremetal backend + BSP, or Linux backend + its bundled liburing, static) and linked with the loader |
| `mlaie_linux_boot.sh` | the Linux boot set: the VE2 common image's kernel, an initramfs (`mlaie_initramfs.py`: `/init` = the loader, `xilinx-aie.ko`, `/dev/console`), a DTB (`mlaie_linux_dt.py`), BL31 built from ATF `plat/amd/versal2` with the kernel as BL33 |
| `mlaie_linux_dt.py` | lopper's Linux domain of the platform SDT reduced to cpus, PSCI, the versal2 EEMI firmware, GIC, timer, UART0 (fixed clock), DDR_LOW0 and the AI Engine; SCMI removed (see Limits); `xlnx,aie-gen` in the driver's numbering |
| `mlaie_board.py` | a farm VEK385 over JTAG: power cycle, `device program <PDI>`, A78 system counter on, then `dow` the baremetal loader -- or the kernel, DTB and initramfs (`dow -data`) and BL31 -- and `con`; prints the console until `MLAIE END` |
| `mlaie_report.py` | the log -> performance table; fails unless every run completed with the checksum the aiehlc board benches verified (GOLDEN PASS); `--expect` also the cycles against `expected.json` `board_mlaie` |

The static numbers are the kernels' own code, so they must equal the aiehlc / `build.sh` ones exactly, and do.
The cycles need not: the design places the operands differently (below).

## Results (VEK385 vek385-12, 2026-12-06 / 07, mlir-aie 1.4.6.dev115+ge5bf408)

Static, both compilers: every kernel identical to `expected.json` (`check_static: PASS` against `nightly` and
against `patched`); with the 0001-only compiler labelled `patched` the check fails on `mm_i8_2x4`,
`mm_i8_2x4_unrolled` and `gemm_bf16`, as it should.

Board, core cycles per call (last of 4 calls; MAC efficiency in brackets), every checksum right:

| kernel | nightly (mlir-aie) | 0001-0003 (mlir-aie) | 0001-0003 vs nightly | nightly (aiehlc) | 0001-0003 (aiehlc) |
|---|---|---|---|---|---|
| `mm_i8_2x2` | 1547 (49.6 %) | 1547 (49.6 %) | same | 1713 | 1713 |
| `mm_i8_2x4` | 986 (77.9 %) | 986 (77.9 %) | same | 1154 | 1154 |
| `mm_i8_2x4_unrolled` | 1142 (67.3 %) | **931 (82.5 %)** | **-18.5 %** | 1164 | 1021 |
| `gemm_i16` | 481 (79.8 %) | **463 (82.9 %)** | **-3.7 %** | 526 | 508 |
| `gemm_bf16` | 535 (35.9 %) | **399 (48.1 %)** | **-25.4 %** | 581 | 453 |
| `fir_i16` | 2998 | 2998 | same | 3027 | 3027 |
| `ew_i8` | 526 | 526 | same | 581 | 581 |

The same counts, cycle for cycle, from every loader and run: the first loader (aiehlc's runtime, two runs,
2026-12-06), the aie-rt-only baremetal loader and the aie-rt-only Linux loader (kernel 6.6, `xilinx-aie`), all on
vek385-12 2026-12-07. The first call of an int8 GEMM is 2 cycles longer than the other three.

**What it shows.** The changes help the same four kernels under mlir-aie as under aiehlc, in the same direction and
by a little more, and change nothing on the controls. Every kernel is faster in the mlir-aie build, with either
compiler, because of where the operands are: the mlir-aie design puts a, b and c in three different banks (a in
bank 2, b in bank 0, c in bank 1), while the aiehlc bench's DMA buffers put A (`0x78000`) and most of B
(`0x79800`-`0x7c7ff`) in bank 2, so a MAC loop that loads A and B in the same cycle stalls on the bank. That is the
memory-bank share of the remaining cycles noted in `../REPORT.md`; the kernels' code is byte-for-byte the same.

## Linux on the VEK385 (what `mlaie_linux_boot.sh` works around)

No VEK385 Linux image exists for these boards, so the bench builds its own boot from generic parts, booted over
JTAG on the board's usual PDI: the Versal Gen2 common kernel, a versal2 BL31 built from ATF, a DTB from the
platform's system device tree, and an initramfs that is only the loader and the AI Engine driver. Each of these was
needed, in the order the board showed them:

| symptom on the console | cause | what the bench does |
|---|---|---|
| (the prebuilt common image) | its `bl31.elf` / u-boot are Versal Gen1 (`plat/xilinx/versal`, OCM `0xfffe0000`) | BL31 from ATF `plat/amd/versal2`, reset to BL31, the kernel as BL33 at `0x200000`, x0 = the DTB (one patched line) |
| oops in `smc_chan_free` after `scmi_probe`: `Timeout waiting for a free TX channel` / `unable to communicate with SCMI` | the platform DT's SCMI (SMC `0xc2002001`, shmem `0x20001000`) is served by newer firmware; an upstream BL31 has SCMI only when built `TFA_NO_PM=1` | the DT drops SCMI; UART0 gets a fixed clock at its `xlnx,clock-freq` |
| `xilinx-ai-engine ...: Invalid device generation` | the 6.6 driver numbers AIE2PS 3 (1 AIE, 2 AIE-ML); the platform DT writes 5 (aie-rt's numbering) | `xlnx,aie-gen = [03]` (`--aie-gen`) |
| oops in `aie_npi_set_protected_register` | no `aie_npi` child under the ai-engine node (lopper does not write one) | `aie_npi@f6d50000` (`--aie-npi`) |
| `aiepart_3_4: Invalid/Unsupported ioctl command 1075855619` | `AIE_PARTITION_INIT_IOCTL` of the 2026 aie-rt uapi is unknown to the 6.6 driver | the loader goes on without it ... |
| `Tile(0,3) is gated`, every register write fails | ... so the partition stays clock gated | ... ungates the columns (column-clock backend op with the **absolute** column: the driver rejects 0..3 with `Invalid range to set column clocks`) and requests all tiles |
| oops in the partition teardown | the 6.6 driver's teardown of a partition it never initialized | the loader skips the teardown then, and prints `MLAIE END` first |
| a kernel message spliced into an `MLAIE` line | printk shares the console | `/init` lowers the console log level; the report fails when it read fewer runs than `MLAIE END` counts |

A newer kernel whose driver has the partition-init ioctl takes the normal path (`XAie_PartitionInitialize`,
teardown) with the same loader. The kernel Image (26 MB) takes ~250 s over JTAG; the rest of the boot ~3 s.

## Limits

* The runtime part of mlir-aie (XRT / HSA host runtimes, `KernelDesign.cycles_per_call` with trace) targets Ryzen
  AI NPUs under Linux; it does not drive these VEK385 boards, so the loader is plain aie-rt. mlir-aie is used for
  what it does for any AIE2PS core: the design, placement, buffer addresses, linking and the stack check.
* The loader's partition is 4 columns at column 3 and the core tile (0, 3) of it, as in the aiehlc benches, so
  the cycles compare; `-DMLAIE_START_COL / NUM_COLS / ROW` move it.
* `aiecc` refused the nightly `mm_i8_2x4_unrolled` with its default 1 KB stack (it measured 4.5 KB of spills);
  the design gives every core 8 KB.
* The farm host does not mount the build machine's scratch disk: `mlaie_board.py` copies the files to
  `~/mlaie_board` on it (`--remote-dir`); the PDI path is read on the farm host as given.
