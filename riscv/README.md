# riscv: a five-stage RV32I processor

A small pipelined RISC-V core in Verilog with forwarding, load-use stalls, a branch predictor and machine-mode traps. Most of the work here is the checking: the official tests, an instruction by instruction comparison with Spike, coverage counters and planted bugs.

**It ran in simulation (Icarus Verilog) and went through synthesis and place and route for an iCE40 FPGA. It was never put on an FPGA or a chip.** Built with Claude Code (Opus 5.6, and Sonnet 5.6 for the branch predictor) as a coding assistant. [EXPLAIN.md](EXPLAIN.md) walks through the design in plain words. [SOC.md](SOC.md) is about the memory handshake, the small computer around the core, and its clock speed.

![Eleven instructions moving through the pipeline](docs/img/pipeline.svg)

## Try it

```sh
sudo apt install make python3 iverilog yosys nextpnr-ice40     # Ubuntu
pip install -r fpga/requirements.txt    # optional, in a virtual environment: the pinned tools used below
make demo                               # about 2 minutes, no RISC-V compiler needed
```

It runs a small program on the computer of [SOC.md](SOC.md) in simulation, runs the synthesized iCE40 netlist, places and routes it, and prints this. Copied from a CI log, pinned tools:

```text
program: prebuilt sw/soc/hello.hex (no RISC-V compiler here; `make setup` fetches one)

[1/3] simulating the Verilog of the small computer
serial output, then the echo of one byte, "a", sent to it:
  | Hello from RV32I
  | primes: 2 3 5 7 11 13 17 19 23 29 31 37 41 43 47 53 59
  | > A

[2/3] the synthesized iCE40 netlist, same test
  yosys 0.72: the netlist sends the same 75 bytes

[3/3] place and route
  nextpnr 0.11.1, seeds 1, 2, 3

The core, counted in simulation, from reset until the greeting is sent
  clocks                      76,101
  instructions                2,421
  CPI                         31.43, waits for the serial port included
  CPI without those waits     1.13
  waiting for the serial port 96.4% of all clocks
  load-use stalls             0.4% of the clocks without waits
  flushes (2 clocks each)     10.8% of the clocks without waits
  predictor hit rate          76.1% of 620 branches and jumps

Serial line, computed from simulated clocks at 12 MHz. Not measured on a board
  throughput                  11,527 bytes/s while printing (the line allows about 11,500)
  echo latency                84.4 us, 1,013 clocks: first bit in to first bit out, one byte

iCE40 UP5K, the whole small computer. Tool estimates, no FPGA involved
  LUT4 / flip-flops / BRAM    2,741 of 5,280 / 917 / 26 of 30
  Fmax                        12.9 MHz, median of 3 seeds (12.9 to 13.1); the board clock is 12 MHz

This has never run on an FPGA or a board.
```

- **The CPI of 31 is the serial port.** The program spends almost all its time waiting to send the next byte. The core's own CPI here is 1.13.
- **Other tools give other estimates.** With Ubuntu 24.04's own yosys 0.33 and nextpnr 0.6, also run in CI: 2,688 LUT4 and **11.5 MHz, below the board's 12 MHz**. So 12 MHz depends on the tool version.
- Without yosys or nextpnr the demo skips those steps and says so. Only Icarus Verilog is required.
- The program is prebuilt in `sw/soc/hello.hex`, from `sw/soc/hello.c` with the GCC 15.2 that `make setup` fetches. `python3 tools/demo.py hex` builds it again. CI fails if it is out of date.

## Results

Every number is from a CI run on 24 Dec 2026 (UTC), with Icarus Verilog, GCC 15.2 and Spike commit `df96bd60`. CI runs the same commands on every change here. The generic cell count is from yosys 0.33, everything about the iCE40 from yosys 0.72 and nextpnr.

| What | Result | Command |
|---|---|---|
| Official riscv-tests, `rv32ui-p` | 43 of 43 pass, with block RAM timing and again with 40 % random waits. Test sources and start-up code are unchanged | `make tests` |
| Random programs, core against Spike | 1,000 of 1,000 match, 1,256,625 instructions, 14,218 of them trapped. Each program runs twice: block RAM timing, then random waits | `make random N=1000` |
| Timing of the same programs | with block RAM timing, every clock matches a second model of the pipeline and the predictor, written in Python | `make random N=1000` |
| Coverage of hazards, flushes, predictions, traps, byte lanes and the memory handshake | 141 of 141 cases hit, the rarest 89 times. 8 cases that must never happen: seen 0 times | `make random N=1000` |
| Traps and CSRs: official machine-mode tests, `rv32mi-p` | 12 of 12 pass, with and without random waits. 4 more tests need registers that this core does not have. [Details](#traps-and-csrs) | `make traps` |
| Traps and CSRs: directed test `sw/traps.S` | 32 cases, all right in 25 of 25 runs: one with block RAM timing, 24 with random waits | `make traps` |
| Traps and CSRs: bounded formal check | 10 rules, no counterexample up to clock 15 after reset with memories that wait as they like, and up to clock 25 with block RAM timing | `make formal-traps formal-traps-ram` |
| Planted trap bugs | 27 of 27 caught in simulation: 27 by the directed test, 12 by `rv32mi`. 26 of them were tried with the formal rules, and all 26 were caught | `make trap-bugs formal-trap-bugs` |
| Planted bugs | 46 of 46 caught, 9 of them in the predictor and 12 in the memory handshake | `make mutants` |
| Bounded formal check with riscv-formal | no counterexample for the 37 RV32I instructions up to clock 15 after reset with memories that wait as they like, and up to clock 25 with block RAM timing. Of the 46 bugs above, 34 were tried here and 32 caught; 12 were not tried. 6 new ones were all caught. [Details](#bounded-formal-check) | `make formal`, `make formal-bugs` |
| CPI on six C programs | 1.00 to 1.27 with the predictor, 1.26 to 1.61 without | `make programs` |
| Size of the core, yosys estimate | 10,696 generic cells, 2,565 of them flip-flops. iCE40 mapping: 2,431 LUT4, 708 flip-flops, 10 block RAMs | `make timing` (`make synth` uses another yosys and counts slightly differently) |
| Core alone on an iCE40 UP5K | 13.7 MHz (median of 10 seeds, 13.3 to 14.3), an estimate by nextpnr | `make timing` |
| Small computer on an iCE40 UP5K | 13.1 MHz (median of 10 seeds, 12.9 to 13.4), an estimate by nextpnr. The board's clock is 12 MHz | `make timing` |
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

These are small loop-heavy programs, which suit a small predictor. The predictor also makes the longest path longer. The [next section](#what-the-predictor-and-forwarding-cost) has the price.

Spike has no pipeline, so it can only say that the values are right. The clock counts are checked against `Predictor` and `timing` in `tools/rv.py`: a model that reads only the list of finished instructions and says on which clock each one must finish.

### What the predictor and forwarding cost

Each can be switched off with a parameter of `rtl/rv32_core.v`. `FORWARD = 0` makes an instruction wait in ID until every value it reads is in the register file.

**These are estimates by yosys and nextpnr for an iCE40 UP5K. Nothing was measured on a chip.** Fmax is the median of 10 seeds.

| | LUT4, core | Flip-flops | Block RAMs | Fmax, core alone | Fmax, small computer | CPI |
|---|---|---|---|---|---|---|
| the core as it is | 2,431 | 708 | 10 | 13.7 MHz | 13.1 MHz | 1.00 to 1.27 |
| without the predictor | 2,162 | 587 | 4 | 15.3 MHz | 13.9 MHz | 1.26 to 1.61 |
| without forwarding | 2,243 | 708 | 10 | 16.2 MHz | 17.3 MHz | 1.30 to 1.87 |

- **Predictor:** 269 LUT4, 121 flip-flops and 6 block RAMs. In the small computer the clock could be 6 % faster without it. It saves 18 to 32 % of the clocks, so it wins.
- **Forwarding:** 188 LUT4. In the small computer the clock could be 32 % faster without it. The six programs then need 19 to 80 % more clocks. If each version ran at its own Fmax, forwarding would win clearly on four programs (7 to 27 % less time), tie on `list`, and lose on `sieve` (11 % more time). The board's clock is fixed at 12 MHz, and there forwarding always wins.
- **The critical path** of the small computer starts at the block RAM: a loaded byte is moved into place and forwarded into EX, two registers are compared for a branch, the next pc is compared with the guess, and the result picks the next fetch address, where it reaches the predictor's table. Without forwarding it starts at the register file instead. [SOC.md](SOC.md#clock-speed) has the details.
- Do not read much into small differences. Another version of the source, or another yosys, moves these numbers by a few percent.

"The core alone" sits between registers that stand in for the memories (`fpga/core_pins.v`), because it has more ports than the chip has pins. Those registers are not in the LUT4 and flip-flop columns.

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
- `rv32ui` tests user-level instructions, so it is no surprise that it misses most trap bugs. The next section is about those.

### Traps and CSRs

A trap is where many small things must happen at once: the right cause, address and value are saved, interrupts go off, nothing younger has an effect, and everything older still finishes. Three checks look at that.

1. **The official machine-mode tests** (`rv32mi`), not written here. 12 of the 16 run. `breakpoint`, `zicntr`, `instret_overflow` and `pmpaddr` need debug triggers, counters or memory protection, which this core does not have.
2. **A directed test**, `sw/traps.S`. 32 cases with expected values written by hand from the specification: every cause, ten instruction words that do not exist, every CSR, a trap next to a load, a store, a CSR write or another trap, and a trap inside a trap handler.
3. **A bounded formal check**, `formal/traps.sv`. It keeps its own copy of the CSRs, from nothing but the list of finished instructions, and compares. A solver looks for any program and any memory answers that break a rule.

| Rule | What must be true | Clocks, with waits | Clocks, block RAM timing | Result |
|---|---|---|---|---|
| `trap_when` | an instruction traps exactly when it should: all 2^32 instruction words, misaligned loads, stores and jumps, unknown and read-only CSRs | 5 to 15 | 5 to 25 | no counterexample |
| `trap_next` | a trap goes to `mtvec`, `mret` goes to `mepc`, the other system instructions go to the next one | 5 to 15 | 5 to 25 | no counterexample |
| `trap_quiet` | a trap writes no register and no memory | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mepc` | a read of `mepc` gives the address of the last trap, or what a program wrote | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mcause` | the same for the reason of the trap | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mtval` | the same for the bad address or the instruction word | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mstatus` | a trap moves MIE to MPIE and clears MIE, `mret` moves it back | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mtvec` | a read gives the last value written, low two bits 0 | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mscratch` | the same, with all 32 bits, for all six CSR instructions | 5 to 15 | 5 to 25 | no counterexample |
| `csr_fixed` | `misa`, `mie`, `mip` and the id registers have their fixed values | 5 to 15 | 5 to 25 | no counterexample |

It is a bounded search, not a proof: nothing is said about later clocks. The rules use the core's own trap decision for older instructions, so they count only together with `trap_when`. The `cover` check shows that the solver does reach the hard moments: a trap while the instruction behind it stalls for a load, a trap that had to wait for the memory, a trap that needs the value of the load before it, a trap inside a handler, and a return with `mret`.

**No bug was found in the core.** The planted bugs show that the checks can fail. "Runs" is how many of the 25 runs of `sw/traps.S` failed.

| Planted bug | `rv32mi` | `sw/traps.S` | Formal rule | Counterexample |
|---|---|---|---|---|
| mepc is the pc after the trap | 5 of 12 | 25 of 25, case 3 | `csr_mepc` | clock 8 |
| trap does not save mepc | 5 of 12 | 25 of 25, case 3 | `csr_mepc` | clock 8 |
| ECALL reports cause 8 (user mode) | missed | 25 of 25, case 3 | `csr_mcause` | clock 8 |
| misaligned store reports a load | 3 of 12 | 25 of 25, case 7 | `csr_mcause` | clock 8 |
| mtval of an illegal instruction is 0 | missed | 25 of 25, case 14 | `csr_mtval` | clock 8 |
| mtval of a misaligned jump is the pc | 1 of 12 | 25 of 25, case 9 | `csr_mtval` | clock 8 |
| trap leaves MIE on | missed | 25 of 25, case 3 | `csr_mstatus` | clock 9 |
| MRET does not restore MIE | missed | 25 of 25, case 3 | `csr_mstatus` | clock 9 |
| MRET goes to mtvec | 12 of 12 | 25 of 25, case 3 | `trap_next` | clock 6 |
| trap goes to mepc | 12 of 12 | 25 of 25, no end | `trap_next` | clock 6 |
| misaligned jump does not trap | 1 of 12 | 25 of 25, case 19 | `trap_when` | clock 5 |
| branch traps although it is not taken | 1 of 12 | 25 of 25, case 12 | `trap_when` | clock 5 |
| unknown CSR reads 0 and does not trap | missed | 25 of 25, case 20 | `trap_when` | clock 5 |
| write to a read-only CSR does not trap | missed | 25 of 25, case 21 | `trap_when` | clock 5 |
| 64-bit store is not illegal | missed | 25 of 25, case 15 | `trap_when` | clock 5 |
| CSRRC sets the bits | 1 of 12 | 25 of 25, case 2 | `csr_mscratch` | clock 6 |
| CSRRWI takes the register, not the number | 1 of 12 | 25 of 25, no end | `csr_mscratch` | clock 6 |
| mepc keeps its low two bits | missed | 25 of 25, case 1 | `csr_mepc` | clock 6 |
| mtvec keeps its low two bits | missed | 25 of 25, case 1 | `csr_mtvec` | clock 6 |
| mstatus.MPP reads 0 | missed | 25 of 25, case 1 | `csr_mstatus` | clock 5 |
| misa claims a multiplier | missed | 25 of 25, case 1 | `csr_fixed` | clock 5 |
| trap is lost during a load-use stall | missed | 12 of 25, case 24 | `trap_when` | clock 5 |
| trap saves its state in every clock of a wait | missed | 11 of 25, case 30 | `csr_mstatus` | clock 9 |
| trapped load still writes rd | 1 of 12 | 25 of 25, case 5 | `trap_quiet` | clock 5 |
| stall beats a trap | missed | 12 of 25, case 24 | `pc_fwd` | clock 8 |
| CSRRS with x0 counts as a write | 12 of 12 | 25 of 25, no end | `trap_when` | clock 5 |
| EX acts again in every clock of a wait | missed | 23 of 25, no end | `csr_mscratch` | clock 7 |

- All 27 are caught in simulation, and all 26 that were tried with the formal rules. `stall beats a trap` breaks no trap rule, only the next pc. The `pc_fwd` check of the next section finds it.
- `rv32mi` misses 15. It accepts a 0 in `mtval`, its start-up code treats every kind of `ecall` the same, and it never looks at `MIE` after a trap.
- The bugs around a stall or a wait fail only some of the 25 runs, because the waits must fall in the right clock. The solver picks the waits itself.

### Bounded formal check

[riscv-formal](https://github.com/YosysHQ/riscv-formal) (commit `c992aa61`) has its own model of every RV32I instruction. A simulation tries some programs. Here a solver looks for any program, any memory answers and any register contents that make the core break a rule. The core reports each finished instruction through an RVFI port that only this check compiles.

**It is a bounded search, not a proof.** Clock 0 is the reset and the first instruction finishes in clock 5. Nothing is said about later clocks than the ones in the table.

It runs twice. `make formal` lets the memories refuse a request and answer late as the solver likes, and reaches clock 15. `make formal-ram` uses block RAM timing only and reaches clock 25. `liveness` uses block RAM timing in both, or nothing would have to finish.

| Check | What must be true | Clocks, block RAM timing | Result |
|---|---|---|---|
| `insn_*`, 37 checks | result, next pc, memory address, byte lanes and store data are right, and a misaligned access or jump traps | 5 to 25 | no counterexample |
| `reg` | an instruction reads the value that the last older instruction wrote | 5 to 18 | no counterexample |
| `pc_fwd` | the next instruction to finish is the one at the next pc, also into a trap handler | 5 to 25 | no counterexample |
| `liveness` | the next instruction finishes at most 3 clocks later | 8 to 25 | no counterexample |
| `ill` | the all-zero instruction traps and writes nothing | 5 to 25 | no counterexample |
| `bus_imem` | the instruction is the word that the memory holds at its pc | 5 to 25 | no counterexample |
| `bus_dmem` | a load sees the older stores, and nothing else writes. Our own addition: a trapped instruction writes no memory and no register | 5 to 25 | no counterexample |
| `pc_bwd`, `causal`, `unique` | instructions finish once and in order | 5 or 8 to 25 | no counterexample, but see below |
| `cover` | ten finished instructions, a right guess of the predictor and a trap with its handler all fit in 15 clocks | 15 | all reached |

With waits (`make formal`) the same 47 checks run from clock 5 to 15, `reg` to 14.

From the CI run of 24 Dec 2026 (UTC): 500 solver runs with waits and 954 with block RAM timing, yosys 0.72 and bitwuzla 0.9.1. No bug was found in the core.

`make formal-bugs` shows that the checks can fail. It tries one clock after the other, with waits, until the solver finds a counterexample. 22 of the bugs come from the list of 34 above, 12 are the memory handshake bugs of [SOC.md](SOC.md) and 6 are new. 12 of the list of 34 were not tried.

| Planted bug | Check | Result |
|---|---|---|
| no forwarding from MEM to rs1 | `reg` | counterexample at clock 6 |
| no forwarding from WB to rs2 | `reg` | counterexample at clock 7 |
| WB wins over MEM (older value) | `reg` | counterexample at clock 7 |
| no register file bypass for rs2 | `reg` | counterexample at clock 8 |
| no load-use stall | `reg` | counterexample at clock 6 |
| load-use stall ignores rs2 | `reg` | counterexample at clock 6 |
| trapped load still writes rd | `reg` | counterexample at clock 9 |
| x0 is forwarded from MEM | `insn_add` | counterexample at clock 6 |
| jump does not flush ID | `pc_fwd` | counterexample at clock 6 |
| jump does not flush IF | `pc_fwd` | counterexample at clock 7 |
| stall beats a trap | `pc_fwd` | counterexample at clock 8 |
| a stalled instruction runs twice | `pc_fwd` | counterexample at clock 7 |
| predictor: not-taken guess is never checked | `insn_beq` | counterexample at clock 8 |
| predictor: a non-jump is never checked | `insn_addi` | counterexample at clock 8 |
| branch compares the old rs2 | `insn_blt` | counterexample at clock 6 |
| branch offset is not sign-extended | `insn_bne` | counterexample at clock 5 |
| JALR keeps bit 0 of the target | `insn_jalr` | counterexample at clock 5 |
| LB is not sign-extended | `insn_lb` | counterexample at clock 5 |
| SH always writes the low half | `insn_sh` | counterexample at clock 5 |
| SRA shifts in zeros | `insn_sra` | counterexample at clock 5 |
| opcode 0 is not illegal | `ill` | counterexample at clock 5 |
| every trap writes memory | `ill` | counterexample at clock 5 |
| kept instruction is overwritten | `bus_imem` | counterexample at clock 8 |
| trapped store still writes memory | `bus_dmem`, our own rule | counterexample at clock 5 |
| stall does not look at ex_valid | `liveness` | counterexample at clock 8 |
| misaligned check drops the carry | `insn_lw` | counterexample at clock 5 |
| jump forgets a fetch that is still owed | `pc_fwd` | counterexample at clock 7 |
| pc moves on when the fetch was refused | `pc_fwd` | counterexample at clock 7 |
| second fetch while one is owed | `bus_imem` | counterexample at clock 5 |
| no fetch in the clock of an answer | `liveness` | counterexample at clock 8 |
| fetch goes on while ID is full | `bus_imem` | counterexample at clock 7 |
| instruction is lost while ID waits | `pc_fwd` | counterexample at clock 8 |
| kept instruction survives a jump | `pc_fwd` | counterexample at clock 7 |
| load does not wait for its answer | `insn_lw` | counterexample at clock 5 |
| refused request counts as taken | `bus_dmem` | counterexample at clock 6 |
| access behind a late load is made twice | `bus_dmem` | counterexample at clock 5 |
| loaded value is lost while MEM waits | `insn_lw` | counterexample at clock 6 |
| EX acts again in every clock of a wait | `pc_fwd` | counterexample at clock 10 |
| FENCE.I does not flush | `pc_fwd` | nothing found up to clock 15 |
| stall after every load | `liveness` | nothing found up to clock 15 |
| jump does not flush IF, tried again | `pc_bwd` | nothing found up to clock 15 |

So 38 of the 40 bugs are caught. The last row is the flush bug again, run only to show what `pc_bwd` does not see. Two bugs are outside what these checks can see. FENCE.I matters only when a program rewrites its own code. A stall after every load is slow but correct, and still within the 3 clocks. The simulation above catches both.

What this does not cover:

- riscv-formal itself says nothing about CSRs, `mret`, `ecall`, `ebreak` and most illegal instructions. The rules in [Traps and CSRs](#traps-and-csrs) are ours, so the core and its check have the same author there. `rv32mi` and Spike do not.
- The memory values are free: two reads of one address may differ. Only `bus_imem` and `bus_dmem` hold one address constant or follow its stores. No check ties the two memories together, so self-modifying code is outside.
- Reset is held for one clock and never used again. The registers start with any value.
- `pc_bwd`, `causal` and `unique` are made for cores that finish instructions out of order. This core has one exit and a counter there, so they can hardly fail. The last row of the table shows it for `pc_bwd`. No bug was planted for the other two.
- The RVFI port has the same author as the core. If it reports something wrong, a check can miss a bug.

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
make demo             # the small computer end to end, see Try it
make setup            # once: compiler, riscv-tests and Spike into deps/ (about 5 GB, Spike takes minutes to build)
make tests            # the official riscv-tests
make random N=1000    # random programs against Spike, with coverage
make programs         # CPI of six C programs
make mutants          # 46 planted bugs
make traps            # rv32mi and the directed trap test
make trap-bugs        # 27 planted trap bugs
make synth            # yosys cell counts
make formal           # bounded formal check. Needs sby, yosys and bitwuzla, not `make setup`
make formal-bugs      # 41 planted bug runs for the formal check
make formal-traps     # the trap and CSR rules. formal-traps-ram: block RAM timing
make formal-trap-bugs # 26 planted trap bugs for them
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
| `tools/formal.py` | runs riscv-formal on the core and on planted bugs |
| `formal/checks.cfg`, `formal/wrapper.sv` | which checks run, and the core with free memories around it |
| `formal/traps.sv` | the trap and CSR rules, with their own copy of the CSRs |
| `sw/traps.S`, `tools/traps.py` | the directed trap test, and what runs it and `rv32mi` |
| `fpga/core_pins.v` | registers around the core, only for the timing tool |
| `sw/misaligned.S` | trap handler that does misaligned loads and stores in software |

## Limits

- One unanswered request per memory port. No caches, no standard bus.
- The predictor has 16 entries, direct mapped, with no return address stack and no global history. A return from a function called in two places is often guessed wrong. Only one size was measured.
- The timing model and the predictor have the same author. It is a second implementation, not an outside reference.
- RV32I with `Zicsr` and `Zifencei`, machine mode only. No interrupts, no M or C extension.
- Not every machine-mode register of the specification is there: no `mstatush`, no counters such as `mcycle`, no memory protection. The specification requires `mstatush`, `mcycle`, `minstret` and the `mhpmcounter` registers in RV32 machine mode, even if they only read zero. This core traps on them instead, so it does not fully follow the specification there. `mtvec` has one mode only: every trap goes to one address.
- The core traps on misaligned loads and stores. The official test `ma_data` passes with the software handler above, which is linked in for that test only.
- Spike is compared after the run, from two logs. It is the same check as lockstep, but it does not stop the simulation at the first difference.
- The formal checks are bounded: 15 clocks after reset with waits, 25 with block RAM timing. The register check stops at 14 and 18. They are no proof either.
- Random tests and coverage are not proof, and the coverage list was written by the author of the core.
- Cell counts are a mapping estimate from yosys. The clock speed is an estimate from nextpnr. See the limits in [SOC.md](SOC.md).
