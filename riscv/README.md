# riscv: a five-stage RV32I processor

A small pipelined RISC-V core in Verilog with forwarding, load-use stalls, branch flushes and machine-mode traps. Most of the work here is the checking: the official tests, an instruction by instruction comparison with Spike, coverage counters and planted bugs.

**It ran in simulation (Icarus Verilog) and in yosys. It was not put on an FPGA or a chip.** Built with Claude Code (Opus 5.6) as a coding assistant. [EXPLAIN.md](EXPLAIN.md) walks through the design in plain words.

![Eleven instructions moving through the pipeline](docs/img/pipeline.svg)

## Results

Measured on 23 Dec 2026 with Icarus Verilog 12.0, yosys 0.52, GCC 15.2 and Spike commit `df96bd60`. CI runs the same commands on every change here and gets the same numbers, except the size: its older yosys 0.33 gives 7,778 generic cells and 1,943 LUT4.

| What | Result | Command |
|---|---|---|
| Official riscv-tests, `rv32ui-p` | 43 of 43 pass. Test sources and start-up code are unchanged | `make tests` |
| Random programs, core against Spike | 1,000 of 1,000 match, 808,834 instructions, 14,542 of them trapped | `make random N=1000` |
| Timing of the same programs | every clock is explained: 1 per instruction, 1 per load-use wait, 2 per flush | `make random N=1000` |
| Coverage of hazards, flushes, traps and byte lanes | 106 of 106 cases hit, the rarest 379 times. 4 cases that must never happen: seen 0 times | `make random N=1000` |
| Planted bugs | 24 of 24 caught | `make mutants` |
| CPI on six C programs | 1.26 to 1.61 | `make programs` |
| Size, yosys estimate | 7,693 generic cells, 1,541 of them flip-flops (992 are the registers x1 to x31). iCE40 mapping: 1,995 LUT4, 521 flip-flops, 4 block RAMs | `make synth` |

### Planted bugs

Each row is one bug put in a copy of the core. The numbers say how many tests or programs noticed it.

| Planted bug | riscv-tests | Spike comparison | Timing rule |
|---|---|---|---|
| no forwarding from MEM to rs1 | 43 of 43 | 40 of 40 | 36 of 40 |
| no forwarding from MEM to rs2 | 43 of 43 | 40 of 40 | missed |
| no forwarding from WB to rs1 | 40 of 43 | 40 of 40 | 26 of 40 |
| no forwarding from WB to rs2 | 7 of 43 | 40 of 40 | missed |
| WB wins over MEM (older value) | 43 of 43 | 40 of 40 | 5 of 40 |
| x0 is forwarded from MEM | 16 of 43 | 17 of 40 | missed |
| no register file bypass for rs2 | 7 of 43 | 40 of 40 | 1 of 40 |
| branch compares the old rs2 | 2 of 43 | 32 of 40 | missed |
| no load-use stall | 7 of 43 | 40 of 40 | 40 of 40 |
| load-use stall ignores rs2 | 2 of 43 | 40 of 40 | 40 of 40 |
| stall after every load | missed | missed | 40 of 40 |
| stall when the field is not a register | missed | missed | 19 of 40 |
| jump does not flush ID | 43 of 43 | 40 of 40 | 40 of 40 |
| jump does not flush IF | 10 of 43 | 40 of 40 | 40 of 40 |
| FENCE.I does not flush | missed | 36 of 40 | 39 of 40 |
| trapped load still writes rd | missed | 40 of 40 | 3 of 40 |
| stall beats a trap | missed | 36 of 40 | missed |
| LB is not sign-extended | 5 of 43 | 39 of 40 | missed |
| LH extends the sign of bit 7 | 2 of 43 | 39 of 40 | missed |
| branch offset is not sign-extended | 35 of 43 | 40 of 40 | missed |
| SRA shifts in zeros | 4 of 43 | 38 of 40 | missed |
| SH always writes the low half | 4 of 43 | 39 of 40 | missed |
| JALR keeps bit 0 of the target | missed | 39 of 40 | missed |
| CSRRS with x0 counts as a write | 43 of 43 | 10 of 40 | missed |

`make mutants` prints this table. No single check is enough:

- The official tests caught 18, the comparison with Spike 22 and the timing rule 12.
- Two bugs only make the core slower. Every value stays right, so only the timing rule sees them.
- The official `fence_i` test passes without the FENCE.I flush. It jumps to the new code, and the flush of that jump hides the bug.
- `rv32ui` tests user-level instructions, so it is no surprise that it misses most trap bugs. The machine-mode suite `rv32mi` was not run.

### Clocks per instruction

![Where the clocks go in six C programs](docs/img/cpi.svg)

| Program | Instructions | Clocks | CPI | Load-use | Flush |
|---|---|---|---|---|---|
| copy | 7,743 | 9,794 | 1.26 | 0.00 | 0.26 |
| crc32 | 15,408 | 19,509 | 1.27 | 0.00 | 0.27 |
| list | 11,502 | 16,881 | 1.47 | 0.00 | 0.47 |
| matmul | 22,789 | 29,416 | 1.29 | 0.00 | 0.29 |
| sieve | 31,577 | 45,544 | 1.44 | 0.06 | 0.38 |
| sort | 13,374 | 21,558 | 1.61 | 0.15 | 0.46 |

`make programs` prints this. Every program is also compared with Spike. The numbers assume a memory that always answers in one clock, so a real system would be slower.

## Run it

Linux on x86-64. Needs `make`, `iverilog`, `yosys`, `python3`, a C++ compiler and `dtc` (Ubuntu: `sudo apt install iverilog yosys device-tree-compiler g++`).

```sh
make setup            # once: compiler, riscv-tests and Spike into deps/ (about 5 GB, Spike takes minutes to build)
make tests            # the official riscv-tests
make random N=1000    # random programs against Spike, with coverage
make programs         # CPI of six C programs
make mutants          # 24 planted bugs
make synth            # yosys cell counts
make plot             # draws the figures again (after make programs)
```

`tools/setup.sh` pins the exact version of all three. `python3 tools/randprog.py 7` prints random program number 7.

## Files

| File | What |
|---|---|
| `rtl/rv32_core.v` | the pipeline: stages, forwarding, stall, flush, traps, loads and stores |
| `rtl/rv32_decode.v`, `rv32_alu.v`, `rv32_regfile.v`, `rv32_csr.v` | decoder, arithmetic, registers, trap registers |
| `tb/tb_core.v` | memory, and a log of every finished instruction |
| `tb/coverage.v` | the coverage counters |
| `tools/randprog.py` | the random program generator |
| `tools/rv.py` | runs the core and Spike, compares them, holds the timing rule |
| `tools/mutants.py` | the planted bugs |
| `sw/misaligned.S` | trap handler that does misaligned loads and stores in software |

## Limits

- Memory must answer in the same clock. There are no wait states, caches or bus.
- RV32I with `Zicsr` and `Zifencei`, machine mode only. No interrupts, no M or C extension.
- The core traps on misaligned loads and stores. The official test `ma_data` passes with the software handler above, which is linked in for that test only.
- Spike is compared after the run, from two logs. It is the same check as lockstep, but it does not stop the simulation at the first difference.
- Random tests and coverage are not proof, and the coverage list was written by the author of the core.
- Cell counts are a mapping estimate from yosys. No place and route, and no clock speed is claimed.
