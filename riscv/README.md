# riscv: a five-stage RV32I processor

A small pipelined RISC-V core in Verilog with forwarding, load-use stalls, a branch predictor and machine-mode traps. Most of the work here is the checking: the official tests, an instruction by instruction comparison with Spike, coverage counters and planted bugs.

**It ran in simulation (Icarus Verilog) and went through synthesis and place and route for an iCE40 FPGA. It was never put on an FPGA or a chip.** Built with Claude Code (Opus 5.6, and Sonnet 5.6 for the branch predictor) as a coding assistant. [EXPLAIN.md](EXPLAIN.md) walks through the design in plain words. [SOC.md](SOC.md) is about the memory handshake, the small computer around the core, and its clock speed.

![Eleven instructions moving through the pipeline](docs/img/pipeline.svg)

## Results

Measured on 23 Dec 2026 with Icarus Verilog, yosys, GCC 15.2 and Spike commit `df96bd60`. CI runs the same commands on every change here. CI has an older yosys, so its size numbers differ.

| What | Result | Command |
|---|---|---|
| Official riscv-tests, `rv32ui-p` | 43 of 43 pass, with block RAM timing and again with 40 % random waits. Test sources and start-up code are unchanged | `make tests` |
| Random programs, core against Spike | 1,000 of 1,000 match, 1,256,625 instructions, 14,218 of them trapped. Each program runs twice: block RAM timing, then random waits | `make random N=1000` |
| Timing of the same programs | with block RAM timing, every clock matches a second model of the pipeline and the predictor, written in Python | `make random N=1000` |
| Coverage of hazards, flushes, predictions, traps, byte lanes and the memory handshake | 141 of 141 cases hit, the rarest 89 times. 8 cases that must never happen: seen 0 times | `make random N=1000` |
| Planted bugs | 46 of 46 caught, 9 of them in the predictor and 12 in the memory handshake | `make mutants` |
| CPI on six C programs | 1.00 to 1.27 with the predictor, 1.26 to 1.61 without | `make programs` |
| Size of the core, yosys estimate | 10,649 generic cells, 2,565 flip-flops. iCE40 mapping: 2,446 LUT4, 708 flip-flops, 10 block RAMs | `make synth` |
| Cost of the predictor | without it: 8,060 generic cells, 1,607 flip-flops; iCE40 2,128 LUT4, 587 flip-flops | `make synth` |
| Small computer on an iCE40 UP5K | 13.4 MHz (median of 10 seeds, 13.0 to 13.7), an estimate by nextpnr. The board's clock is 12 MHz | `make timing` |
| The iCE40 netlist in simulation | prints its text and echoes over the serial line | `make soc-gates` |

### The branch predictor

IF has to pick the next address before the instruction is decoded. A table of 16 entries (a branch target buffer) remembers jumps: the address of the jump, where it went, and a 2-bit counter. A counter of 2 or 3 means "guess taken". EX compares the guessed next address with the real one. If they differ, the two younger instructions are thrown away, as before.

| Program | CPI without | CPI with | Clocks saved |
|---|---|---|---|
| copy | 1.26 | 1.00 | 20.7 % |
| crc32 | 1.27 | 1.03 | 18.3 % |
| list | 1.47 | 1.00 | 31.5 % |
| matmul | 1.29 | 1.05 | 18.4 % |
| sieve | 1.44 | 1.09 | 24.4 % |
| sort | 1.61 | 1.27 | 21.3 % |

These are small loop-heavy programs, which suit a small predictor. The predictor also makes the longest path longer: the estimate for the small computer is 13.4 MHz with it and 14.2 MHz without. That loses 5 % and the predictor saves 18 % to 32 % of the clocks, so it still wins.

Spike has no pipeline, so it can only say that the values are right. The clock counts are checked against `Predictor` and `timing` in `tools/rv.py`: a model that reads only the list of finished instructions and says on which clock each one must finish.

### Planted bugs

Each row is one bug put in a copy of the core. The numbers say how many tests or programs noticed it.

| Planted bug | riscv-tests | Spike comparison | Timing rule | Spike, with waits |
|---|---|---|---|---|
| no forwarding from MEM to rs1 | 43 of 43 | 40 of 40 | 1 of 40 | 40 of 40 |
| no forwarding from MEM to rs2 | 43 of 43 | 40 of 40 | 6 of 40 | 40 of 40 |
| no forwarding from WB to rs1 | 41 of 43 | 40 of 40 | 4 of 40 | 40 of 40 |
| no forwarding from WB to rs2 | 7 of 43 | 40 of 40 | 10 of 40 | 40 of 40 |
| WB wins over MEM (older value) | 43 of 43 | 40 of 40 | 1 of 40 | 39 of 40 |
| x0 is forwarded from MEM | 16 of 43 | 21 of 40 | missed | 14 of 40 |
| no register file bypass for rs2 | 6 of 43 | 40 of 40 | 7 of 40 | 40 of 40 |
| branch compares the old rs2 | 2 of 43 | 29 of 40 | 1 of 40 | 21 of 40 |
| no load-use stall | 7 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| load-use stall ignores rs2 | 2 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| stall after every load | missed | missed | 40 of 40 | missed |
| stall when the field is not a register | missed | missed | 22 of 40 | missed |
| jump does not flush ID | 43 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| jump does not flush IF | 4 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| FENCE.I does not flush | missed | 38 of 40 | 40 of 40 | 31 of 40 |
| predictor: only the direction is checked | missed | 39 of 40 | 39 of 40 | 39 of 40 |
| predictor: not-taken guess is never checked | 36 of 43 | 40 of 40 | missed | 40 of 40 |
| predictor: a non-jump is never checked | missed | 34 of 40 | missed | 34 of 40 |
| predictor: recovery always goes to the target | 36 of 43 | 40 of 40 | 39 of 40 | 40 of 40 |
| predictor: counter does not saturate up | missed | missed | 40 of 40 | missed |
| predictor: counter never counts down | missed | missed | 3 of 40 | missed |
| predictor: target is not updated | missed | missed | 39 of 40 | missed |
| predictor: flushed instructions train it | missed | missed | 40 of 40 | missed |
| predictor: a wrong entry is not dropped | missed | missed | 34 of 40 | missed |
| trapped load still writes rd | missed | 40 of 40 | 1 of 40 | 40 of 40 |
| stall beats a trap | missed | 39 of 40 | missed | 26 of 40 |
| LB is not sign-extended | 5 of 43 | 40 of 40 | missed | 40 of 40 |
| LH extends the sign of bit 7 | 2 of 43 | 40 of 40 | missed | 40 of 40 |
| branch offset is not sign-extended | 35 of 43 | 40 of 40 | missed | 40 of 40 |
| SRA shifts in zeros | 4 of 43 | 40 of 40 | missed | 40 of 40 |
| SH always writes the low half | 4 of 43 | 40 of 40 | missed | 40 of 40 |
| JALR keeps bit 0 of the target | missed | 39 of 40 | 30 of 40 | 39 of 40 |
| CSRRS with x0 counts as a write | 43 of 43 | 9 of 40 | missed | 9 of 40 |
| misaligned check drops the carry | 2 of 43 | missed | missed | missed |

`make mutants` prints this table, and 12 more bugs in the memory handshake: see [SOC.md](SOC.md). No single check is enough. Of all 46:

- The official tests caught 24, the comparison with Spike 29, the timing rule 26 and the comparison with waits 37.
- Eight bugs only make the core slower: two extra stalls, one late fetch and five in the predictor. Every value stays right, so only the timing rule sees them.
- The official `fence_i` test passes without the FENCE.I flush. It jumps to the new code, and the flush of that jump hides the bug.
- `rv32ui` tests user-level instructions, so it is no surprise that it misses most trap bugs. The machine-mode suite `rv32mi` was not run.

### Clocks per instruction

![Where the clocks go in six C programs](docs/img/cpi.svg)

| Program | Instructions | Clocks | CPI | Load-use | Flush |
|---|---|---|---|---|---|
| copy | 7,743 | 7,768 | 1.00 | 0.00 | 0.00 |
| crc32 | 15,408 | 15,933 | 1.03 | 0.00 | 0.03 |
| list | 11,502 | 11,559 | 1.00 | 0.00 | 0.00 |
| matmul | 22,789 | 24,002 | 1.05 | 0.00 | 0.05 |
| sieve | 31,577 | 34,444 | 1.09 | 0.06 | 0.03 |
| sort | 13,374 | 16,976 | 1.27 | 0.15 | 0.12 |

`make programs` prints this. Every program is also compared with Spike. The numbers are for block RAM: always ready, answer in the next clock. They are the same as for the first version of this core, which needed memory that answers in the same clock. Slower memory costs more.

## Run it

Linux on x86-64. Needs `make`, `iverilog`, `yosys`, `python3`, a C++ compiler and `dtc` (Ubuntu: `sudo apt install iverilog yosys device-tree-compiler g++`).

```sh
make setup            # once: compiler, riscv-tests and Spike into deps/ (about 5 GB, Spike takes minutes to build)
make tests            # the official riscv-tests
make random N=1000    # random programs against Spike, with coverage
make programs         # CPI of six C programs
make mutants          # 46 planted bugs
make synth            # yosys cell counts
make soc              # the small computer in simulation, and 7 planted bugs in it
make plot             # draws the figures again (after make programs)
```

`make soc-gates` and `make timing` also need `pip install -r fpga/requirements.txt` (yosys and nextpnr, pinned versions).

`tools/setup.sh` pins the exact version of all three. `python3 tools/randprog.py 7` prints random program number 7.

## Files

| File | What |
|---|---|
| `rtl/rv32_core.v` | the pipeline: stages, forwarding, stall, flush, branch predictor, traps, loads and stores |
| `rtl/rv32_decode.v`, `rv32_alu.v`, `rv32_regfile.v`, `rv32_csr.v` | decoder, arithmetic, registers, trap registers |
| `fpga/soc.v`, `fpga/icebreaker.pcf` | the small computer and the pins of an iCEBreaker board |
| `tb/tb_soc.v`, `tools/soc.py` | its testbench, synthesis and timing |
| `tb/tb_core.v` | memory with or without waits, and a log of every finished instruction |
| `tb/coverage.v` | the coverage counters |
| `tools/randprog.py` | the random program generator |
| `tools/rv.py` | runs the core and Spike, compares them, holds the timing model |
| `tools/mutants.py` | the planted bugs |
| `sw/misaligned.S` | trap handler that does misaligned loads and stores in software |

## Limits

- One unanswered request per memory port. No caches, no standard bus.
- The predictor has 16 entries, direct mapped, with no return address stack and no global history. A return from a function called in two places is often guessed wrong. Only one size was measured.
- The timing model and the predictor have the same author. It is a second implementation, not an outside reference.
- RV32I with `Zicsr` and `Zifencei`, machine mode only. No interrupts, no M or C extension.
- The core traps on misaligned loads and stores. The official test `ma_data` passes with the software handler above, which is linked in for that test only.
- Spike is compared after the run, from two logs. It is the same check as lockstep, but it does not stop the simulation at the first difference.
- Random tests and coverage are not proof, and the coverage list was written by the author of the core.
- Cell counts are a mapping estimate from yosys. The clock speed is an estimate from nextpnr. See the limits in [SOC.md](SOC.md).
