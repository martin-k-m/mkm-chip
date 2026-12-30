# riscv: a five-stage RV32I processor

A small pipelined RISC-V core in Verilog with forwarding, load-use stalls, a branch predictor and machine-mode traps. Most of the work here is the checking: the official tests, an instruction by instruction comparison with Spike, coverage counters and planted bugs.

**It ran in simulation (Icarus Verilog) and went through synthesis and place and route for an iCE40 FPGA. It was never put on an FPGA or a chip.** Built with Claude Code (Opus 5.6, and Sonnet 5.6 for the branch predictor) as a coding assistant. [EXPLAIN.md](EXPLAIN.md) walks through the design in plain words. [SOC.md](SOC.md) is about the memory handshake, the small computer around the core, and its clock speed. [TIMING.md](TIMING.md) takes the slowest path of the core apart. [CAN.md](CAN.md) is about two such computers that talk over a simulated CAN wire.

![Eleven instructions moving through the pipeline](docs/img/pipeline.svg)

## Try it

```sh
git clone https://github.com/martin-k-m/mkm-chip && cd mkm-chip/riscv
sudo apt install make python3 iverilog yosys nextpnr-ice40     # Ubuntu
pip install -r fpga/requirements.txt    # optional, in a virtual environment: the pinned tools used below
make demo                               # 2 to 4 minutes with all tools, no RISC-V compiler needed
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
  clocks                      76,104
  instructions                2,424
  CPI                         31.40, waits for the serial port included
  CPI without those waits     1.13
  waiting for the serial port 96.4% of all clocks
  load-use stalls             0.4% of the clocks without waits
  flushes (2 clocks each)     10.8% of the clocks without waits
  predictor hit rate          76.1% of 620 branches and jumps

Serial line, computed from simulated clocks at 12 MHz. Not measured on a board
  throughput                  11,527 bytes/s while printing (the line allows about 11,500)
  echo latency                84.4 us, 1,013 clocks: first bit in to first bit out, one byte

iCE40 UP5K, the whole small computer. Tool estimates, no FPGA involved
  LUT4 / flip-flops / BRAM    3,121 of 5,280 / 1,040 / 26 of 30
  Fmax                        12.5 MHz, median of 3 seeds (12.0 to 12.7); the board clock is 12 MHz

This has never run on an FPGA or a board.
```

- **The CPI of 31 is the serial port.** The program spends almost all its time waiting to send the next byte. The core's own CPI here is 1.13.
- **Other tools give other estimates.** With Ubuntu 24.04's own yosys 0.33 and nextpnr 0.6, also run in CI: 3,075 LUT4 and **11.7 MHz, below the board's 12 MHz** (median of 3 seeds, 11.5 to 11.7). So 12 MHz depends on the tool version.
- Without yosys or nextpnr the demo skips those steps and says so. Only Icarus Verilog is required.
- The program is prebuilt in `sw/soc/hello.hex`, from `sw/soc/hello.c` with the GCC 15.2 that `make setup` fetches. `python3 tools/demo.py hex` builds it again. CI fails if it is out of date.

## Results

Every number is from a CI run on 24 Dec 2026 (UTC), with Icarus Verilog, GCC 15.2 and Spike commit `df96bd60`. The size and clock figures of the small computer are from 25 December 2026, after the UART receiver changed. CI runs the same commands on every change here. The generic cell count is from yosys 0.33, everything about the iCE40 from yosys 0.72 and nextpnr.

| What | Result | Command |
|---|---|---|
| Official riscv-tests, `rv32ui-p` | 43 of 43 pass, with block RAM timing and again with 40 % random waits. Test sources and start-up code are unchanged | `make tests` |
| Random programs, core against Spike | 1,000 of 1,000 match, 1,304,581 instructions, 14,195 of them trapped. Each program runs twice: block RAM timing, then random waits. The four other variants of the core match on 200 programs each | `make random N=1000` |
| Timing of the same programs | with block RAM timing, every clock matches a second model of the pipeline and the predictor, written in Python | `make random N=1000` |
| Coverage of hazards, flushes, predictions, traps, byte lanes and the memory handshake | 144 of 144 cases hit, the rarest 66 times. 8 cases that must never happen: seen 0 times | `make random N=1000` |
| Traps and CSRs: official machine-mode tests, `rv32mi-p` | 13 of 13 pass, with and without random waits. 3 more tests need optional registers that this core does not have. [Details](#traps-and-csrs) | `make traps` |
| Traps and CSRs: directed tests `traps.S`, `counters.S`, `access.S` | 74 cases, all right in 25 of 25 runs: one with block RAM timing, 24 with random waits | `make traps` |
| All 4,096 CSR addresses against Spike | 106 exist here. The 88 that only Spike has are all optional | `make traps` |
| A second reset in the middle of 100 random programs | all match Spike afterwards, if the memory keeps its [reset rule](SOC.md#the-handshake) | `make reset` |
| Traps and CSRs: bounded formal check | 12 rules, no counterexample up to clock 15 after reset with memories that wait as they like, and up to clock 25 with block RAM timing. The two rules for the 64-bit counters stop earlier, see below | `make formal-traps formal-traps-ram` |
| Planted trap bugs | 43 of 43 caught in simulation: 43 by the directed tests, 14 by `rv32mi`. 42 of them were tried with the formal rules, and all 42 were caught | `make trap-bugs formal-trap-bugs` |
| Planted bugs | 50 of 50 caught, 9 of them in the predictor and 12 in the memory handshake | `make mutants` |
| Bounded formal check with riscv-formal | no counterexample for the 37 RV32I instructions up to clock 15 after reset with memories that wait as they like, and up to clock 25 with block RAM timing. Of the 50 bugs above, 34 were tried here and 32 caught; 16 were not tried. 6 new ones were all caught. [Details](#bounded-formal-check) | `make formal`, `make formal-bugs` |
| CPI on six C programs | 1.00 to 1.27 with the predictor, 1.26 to 1.61 without | `make programs` |
| Size of the core, yosys estimate | 11,709 generic cells, 2,695 of them flip-flops. iCE40 mapping: 2,837 LUT4, 838 flip-flops, 10 block RAMs | `make timing` (`make synth` uses another yosys and counts slightly differently) |
| Core alone on an iCE40 UP5K | 13.3 MHz (median of 10 seeds, 12.5 to 13.6), an estimate by nextpnr. [The slowest path](TIMING.md), arc by arc | `make timing`, `make sta` |
| Small computer on an iCE40 UP5K | 12.4 MHz (median of 10 seeds, 12.03 to 13.0), an estimate by nextpnr. The board's clock is 12 MHz, so the slowest seed has less than 1 % to spare | `make timing` |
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
| the core as it is | 2,837 | 838 | 10 | 13.3 MHz | 12.4 MHz | 1.00 to 1.27 |
| without the predictor | 2,535 | 717 | 4 | 15.0 MHz | 14.1 MHz | 1.26 to 1.61 |
| without forwarding | 2,677 | 838 | 10 | 15.4 MHz | 16.6 MHz | 1.30 to 1.87 |

- **Predictor:** 302 LUT4, 121 flip-flops and 6 block RAMs. In the small computer the clock could be 13 % faster without it. It saves 18 to 32 % of the clocks, so it wins.
- **Forwarding:** 160 LUT4. In the small computer the clock could be 33 % faster without it. The six programs then need 19 to 80 % more clocks. If each version ran at its own Fmax, `sieve` would need 11 % less time without forwarding and `list` 1 % less, and the other four 7 to 35 % more. On the board, at 12 MHz, only the clock count matters, and forwarding wins on all six.
- **The critical path** of the small computer starts at the block RAM: a loaded byte is moved into place and forwarded into EX, an address is added up from it, and the check whether that address exists decides about a trap, which holds back the training of the predictor. Without forwarding it starts at the register file instead. [SOC.md](SOC.md#clock-speed) has the details.
- Do not read much into small differences. Another version of the source, or another yosys, can move these numbers by 10 %.

"The core alone" sits between registers that stand in for the memories (`fpga/core_pins.v`), because it has more ports than the chip has pins. Those registers are not in the LUT4 and flip-flop columns.

### Planted bugs

Each row is one bug put in a copy of the core. The numbers say how many tests or programs noticed it.

| Planted bug | riscv-tests | Spike comparison | Timing rule | Spike, with waits |
|---|---|---|---|---|
| no forwarding from MEM to rs1 | 43 of 43 | 40 of 40 | 1 of 40 | 40 of 40 |
| no forwarding from MEM to rs2 | 43 of 43 | 40 of 40 | 7 of 40 | 40 of 40 |
| no forwarding from WB to rs1 | 41 of 43 | 40 of 40 | 16 of 40 | 40 of 40 |
| no forwarding from WB to rs2 | 7 of 43 | 40 of 40 | 11 of 40 | 40 of 40 |
| WB wins over MEM (older value) | 43 of 43 | 40 of 40 | missed | 39 of 40 |
| x0 is forwarded from MEM | 16 of 43 | 19 of 40 | missed | 14 of 40 |
| no register file bypass for rs2 | 6 of 43 | 40 of 40 | 5 of 40 | 40 of 40 |
| branch compares the old rs2 | 2 of 43 | 30 of 40 | 5 of 40 | 19 of 40 |
| no load-use stall | 7 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| load-use stall ignores rs2 | 2 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| stall after every load | missed | missed | 40 of 40 | missed |
| stall when the field is not a register | missed | missed | 26 of 40 | missed |
| jump does not flush ID | 43 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| jump does not flush IF | 4 of 43 | 40 of 40 | 40 of 40 | 40 of 40 |
| FENCE.I does not flush | missed | 32 of 40 | 40 of 40 | 25 of 40 |
| predictor: only the direction is checked | missed | 40 of 40 | 40 of 40 | 40 of 40 |
| predictor: not-taken guess is never checked | 36 of 43 | 40 of 40 | missed | 40 of 40 |
| predictor: a non-jump is never checked | missed | 33 of 40 | missed | 33 of 40 |
| predictor: recovery always goes to the target | 36 of 43 | 40 of 40 | 37 of 40 | 40 of 40 |
| predictor: counter does not saturate up | missed | missed | 40 of 40 | missed |
| predictor: counter never counts down | missed | missed | 9 of 40 | missed |
| predictor: target is not updated | missed | missed | 40 of 40 | missed |
| predictor: flushed instructions train it | missed | missed | 40 of 40 | missed |
| predictor: a wrong entry is not dropped | missed | missed | 33 of 40 | missed |
| trapped load still writes rd | missed | 40 of 40 | 1 of 40 | 40 of 40 |
| stall beats a trap | missed | 39 of 40 | missed | 31 of 40 |
| LB is not sign-extended | 5 of 43 | 40 of 40 | missed | 40 of 40 |
| LH extends the sign of bit 7 | 2 of 43 | 40 of 40 | missed | 40 of 40 |
| branch offset is not sign-extended | 35 of 43 | 40 of 40 | missed | 40 of 40 |
| JALR with a wrong funct3 runs | missed | 9 of 40 | 2 of 40 | 9 of 40 |
| load with funct3 = 7 runs | missed | 4 of 40 | missed | 4 of 40 |
| SRLI with a bad funct7 runs | missed | 4 of 40 | missed | 4 of 40 |
| FENCE with a wrong funct3 runs | missed | 9 of 40 | missed | 9 of 40 |
| SRA shifts in zeros | 4 of 43 | 40 of 40 | missed | 40 of 40 |
| SH always writes the low half | 4 of 43 | 40 of 40 | missed | 40 of 40 |
| JALR keeps bit 0 of the target | missed | 40 of 40 | 33 of 40 | 40 of 40 |
| CSRRS with x0 counts as a write | 43 of 43 | 21 of 40 | missed | 21 of 40 |
| misaligned check drops the carry | 2 of 43 | missed | missed | missed |

`make mutants` prints this table, and 12 more bugs in the memory handshake: see [SOC.md](SOC.md). No single check is enough. Of all 50:

- The official tests caught 24, the comparison with Spike 33, the timing rule 26 and the comparison with waits 41.
- Eight bugs only make the core slower: two extra stalls, one late fetch and five in the predictor. Every value stays right, so only the timing rule sees them.
- The official `fence_i` test passes without the FENCE.I flush. It jumps to the new code, and the flush of that jump hides the bug.
- `rv32ui` tests user-level instructions, so it is no surprise that it misses most trap bugs. The next section is about those.

### Cutting a failure down

A random program that fails is about 680 instructions long. `make shrink SEED=7` removes lines and runs the rest again, until no single line and no pair of lines at most 8 apart can go. The result fails the same kind of check: wrong values, wrong timing, wrong values with waits, or a case that must never happen. It must also keep the signature of the first disagreement: what differs (a register, an address, the next pc, a trap too many or too few, late or early) and the class of the instruction (alu, load, store, branch, jump, csr and so on). It must still be a fair test: Spike finishes it, it stays inside RAM, it does not run its data as code, and it runs FENCE.I right after every store into its own code. It is written to `build/shrink/`. All registers start at 0 there. The method is ordinary delta debugging; other RISC-V test tools, such as TestRIG and Cascade, cut programs down too.

To test the tool, `make shrink-bugs` plants each of the 50 bugs above, shrinks the first failing random program, and runs the short program on the core without the bug. One run on 25 Dec 2026, Icarus Verilog 12.0, 4 jobs on a laptop, about 7 minutes:

| Instructions left of the random part | Planted bugs |
|---|---|
| 0: the fixed start and end of every program already fail | 4 |
| 1 or 2 | 20 |
| 3 to 5 | 12 |
| 6 to 10 | 10 |
| 11, 11 and 20 | 3 |
| no failing random program in 200 (`misaligned check drops the carry`) | 1 |

The count leaves out 9 fixed instructions before the random part, and the end and trap handler after it, which every program has. All 49 short programs pass on the core without the bug. This says how short the result is for these planted bugs, one at a time, not for a bug that nobody planted.

**Two bugs at once.** A core can have two bugs, and a short program may show the other one than the long program did. `make shrink-pairs` measures how often. It plants two of the bugs, takes the first failing random program, and finds out which bug its first disagreement comes from: that bug alone gives the same disagreement, the other one alone does not. After shrinking, the short program has drifted if the core with only that bug no longer fails the same kind of check on it. One run on 25 Dec 2026, 120 random pairs, then all pairs in which each bug alone gives the same signature:

| A shorter program must keep | Drifted, random pairs | Median, longest | Drifted, pairs that look alike |
|---|---|---|---|
| the kind of check (the rule before) | 15 of 120 | 2, 10 instructions | 13 of 40 |
| and what differs | 2 of 120 | 3, 11 | not run |
| **and the class of the instruction (the rule now)** | **0 of 120** | 3, 11 | **11 of 40** |
| and funct3, the register and the CSR | 0 of 120 | 2, 79 | not run |

So the signature helps when two bugs look different, and hardly when they look alike. There it may not help at all: in 2 more of the 40 pairs the rule now gives a program that fails with either bug alone, but shows the other bug first. That makes 13 of 40, as many as before. (For the random pairs this adds 1 to the second row and nothing to the others.) 43 of the 1,176 possible pairs look alike; in 3 of them it was not clear which bug came first, and they are left out. 0 of 120 does not mean never. The price: 37 of the 120 programs got longer, by at most 9 instructions, and 10 got shorter. With one bug, 3 of the 49 results are now longer than 10 instructions; none was before. One bug can have more than one signature: the program of 20 instructions must keep a wrong loaded value, while 6 instructions are enough to show the same bug as a wrong memory access. `make shrink-bugs` fails above 11 instructions, and above 20 for that one bug. The signature is a guess at the cause, from the first disagreement only. After a fix, run the long program again.

### Traps and CSRs

A trap is where many small things must happen at once: the right cause, address and value are saved, interrupts go off, nothing younger has an effect, and everything older still finishes. Three checks look at that.

1. **The official machine-mode tests** (`rv32mi`), not written here. 13 of the 16 run. `breakpoint`, `zicntr` and `pmpaddr` need debug triggers, the user-level counters or memory protection. All three are optional, and this core does not have them.
2. **Directed tests** with expected values written by hand from the specification. `sw/traps.S` has 32 cases: ten instruction words that do not exist, a trap next to a load, a store, a CSR write or another trap, and a trap inside a trap handler. `sw/counters.S` has 20 cases about `mcycle`, `minstret` and the registers that read 0. `sw/access.S` has 22 cases about addresses without memory.
3. **A bounded formal check**, `formal/traps.sv`. It keeps its own copy of the CSRs, from nothing but the list of finished instructions, and compares. A solver looks for any program and any memory answers that break a rule.
4. **Every CSR address.** `make traps` reads all 4,096 addresses on the core and on Spike. 106 exist here and 194 on Spike. Every one of the other 88 must be on a list of optional registers (`mcountinhibit`, memory protection, debug triggers), or the run fails.

**What a review found.** Until 24 Dec 2026 the core lacked 92 registers that the specification requires, such as `mcycle` and `mstatush`. The formal rule did not find it, because its list of CSRs was a copy of the core's list. It proved that the core matched our list, not that our list matched the specification. The list in `formal/traps.sv` is now written from the text of the specification, and check 4 asks Spike, which has other authors. The same review found that addresses without memory did not trap, that the reset rule of the memory ports was not written down, and that a trap in a program without a handler started it again.

**Access faults.** The core knows which addresses exist: a RAM and a small window for devices, both parameters. EX checks the address of a load or store with the adder that also makes jump targets. A bad one traps there (cause 5 or 7), and the memory never sees it. A jump to a bad address finishes, and the instruction fetched there traps in EX (cause 1) before it can do anything.

Why in the core, and not an error signal from the memory? The answer of the memory arrives in WB. By then a younger instruction may have written a CSR in EX, and the trap would no longer be precise. The check in EX keeps the rule that every trap is found there. The price: the memory map is fixed when the core is built, and a device cannot report an error of its own.

| Rule | What must be true | Clocks, with waits | Clocks, block RAM timing | Result |
|---|---|---|---|---|
| `trap_when` | an instruction traps exactly when it should: all 2^32 instruction words, misaligned loads, stores and jumps, addresses without memory, unknown and read-only CSRs | 5 to 15 | 5 to 25 | no counterexample |
| `trap_next` | a trap goes to `mtvec`, `mret` goes to `mepc`, the other system instructions go to the next one | 5 to 15 | 5 to 25 | no counterexample |
| `trap_quiet` | a trap writes no register and no memory | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mepc` | a read of `mepc` gives the address of the last trap, or what a program wrote | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mcause` | the same for the reason of the trap | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mtval` | the same for the bad address or the instruction word | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mstatus` | a trap moves MIE to MPIE and clears MIE, `mret` moves it back | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mtvec` | a read gives the last value written, low two bits 0 | 5 to 15 | 5 to 25 | no counterexample |
| `csr_mscratch` | the same, with all 32 bits, for all six CSR instructions | 5 to 15 | 5 to 25 | no counterexample |
| `csr_minstret` | the number of instructions that finished without a trap, 64 bits, or what a program wrote | 5 to 12 | 5 to 20 | no counterexample |
| `csr_mcycle` | the number of clocks, 64 bits. Exact with block RAM timing. With waits only between two bounds, because the record of an instruction does not say in which clock it read the counter | 5 to 10 | 5 to 17 | no counterexample |
| `csr_fixed` | `misa`, `mstatush`, `mie`, `mip`, the id registers and the event counters have their fixed values | 5 to 15 | 5 to 25 | no counterexample |

It is a bounded search, not a proof: nothing is said about later clocks. The two counter rules stop earlier, because 64-bit sums are hard for the solver: with waits it ran out of its 900 seconds from clock 11 (`csr_mcycle`) and 14 (`csr_minstret`) on. The rules use the core's own trap decision for older instructions, so they count only together with `trap_when`. The `cover` check shows that the solver does reach the hard moments: a trap while the instruction behind it stalls for a load, a trap that had to wait for the memory, a trap that needs the value of the load before it, a trap inside a handler, and a return with `mret`.

The planted bugs show that the checks can fail. A run is one directed test with one timing of the memory, 25 for each test.

| Planted bug | `rv32mi` | First directed test that fails, and in how many runs | Formal rule | Counterexample |
|---|---|---|---|---|
| mepc is the pc after the trap | 5 of 13 | `traps.S` case 3, 25 of 25 | `csr_mepc` | clock 9 |
| trap does not save mepc | 5 of 13 | `traps.S` case 3, 25 of 25 | `csr_mepc` | clock 9 |
| ECALL reports cause 8 (user mode) | missed | `traps.S` case 3, 25 of 25 | `csr_mcause` | clock 9 |
| misaligned store reports a load | 3 of 13 | `traps.S` case 7, 25 of 25 | `csr_mcause` | clock 9 |
| mtval of an illegal instruction is 0 | missed | `traps.S` case 14, 25 of 25 | `csr_mtval` | clock 9 |
| mtval of a misaligned jump is the pc | 1 of 13 | `traps.S` case 9, 25 of 25 | `csr_mtval` | clock 9 |
| trap leaves MIE on | missed | `traps.S` case 3, 25 of 25 | `csr_mstatus` | clock 10 |
| MRET does not restore MIE | missed | `traps.S` case 3, 25 of 25 | `csr_mstatus` | clock 10 |
| MRET goes to mtvec | 13 of 13 | `traps.S` case 3, 25 of 25 | `trap_next` | clock 6 |
| trap goes to mepc | 13 of 13 | `traps.S` no end, 25 of 25 | `trap_next` | clock 6 |
| misaligned jump does not trap | 1 of 13 | `traps.S` case 19, 25 of 25 | `trap_when` | clock 5 |
| branch traps although it is not taken | 1 of 13 | `traps.S` case 12, 25 of 25 | `trap_when` | clock 5 |
| unknown CSR reads 0 and does not trap | missed | `traps.S` case 20, 25 of 25 | `trap_when` | clock 5 |
| write to a read-only CSR does not trap | missed | `traps.S` case 21, 25 of 25 | `trap_when` | clock 5 |
| 64-bit store is not illegal | missed | `traps.S` case 15, 25 of 25 | `trap_when` | clock 5 |
| CSRRC sets the bits | 1 of 13 | `traps.S` case 2, 25 of 25 | `csr_mscratch` | clock 6 |
| CSRRWI takes the register, not the number | 1 of 13 | `traps.S` no end, 25 of 25 | `csr_mscratch` | clock 6 |
| mepc keeps its low two bits | missed | `traps.S` case 1, 25 of 25 | `csr_mepc` | clock 6 |
| mtvec keeps its low two bits | missed | `traps.S` case 1, 25 of 25 | `csr_mtvec` | clock 6 |
| mstatus.MPP reads 0 | missed | `traps.S` case 1, 25 of 25 | `csr_mstatus` | clock 5 |
| misa claims a multiplier | missed | `traps.S` case 1, 25 of 25 | `csr_fixed` | clock 5 |
| trap is lost during a load-use stall | missed | `traps.S` case 24, 12 of 25 | `trap_when` | clock 5 |
| trap saves its state in every clock of a wait | missed | `traps.S` case 30, 11 of 25 | `csr_mstatus` | clock 9 |
| load or store outside memory does not trap | missed | `access.S` an access outside RAM, 25 of 25 | `trap_when` | clock 5 |
| only the store traps outside memory | missed | `access.S` an access outside RAM, 25 of 25 | `trap_when` | clock 5 |
| RAM seems twice as big | missed | `access.S` an access outside RAM, 25 of 25 | `trap_when` | clock 5 |
| fetch outside memory does not trap | missed | `access.S` no end, 25 of 25 | `trap_when` | clock 8 |
| store access fault reports a load | missed | `access.S` case 2, 25 of 25 | `csr_mcause` | clock 9 |
| mtval of a fetch fault is the word | missed | `access.S` case 17, 25 of 25 | `csr_mtval` | clock 12 |
| a word from outside memory reports as illegal | missed | `access.S` case 17, 25 of 25 | `csr_mcause` | clock 12 |
| mstatush does not exist | missed | `counters.S` case 1, 25 of 25 | `trap_when` | clock 5 |
| the last event counter does not exist | missed | `counters.S` case 2, 25 of 25 | `trap_when` | clock 5 |
| address 0xB01 exists | missed | `counters.S` case 11, 25 of 25 | `trap_when` | clock 5 |
| minstret counts a trapped instruction | missed | `counters.S` case 8, 25 of 25 | `csr_minstret` | clock 9 |
| minstret counts in every clock of a wait | missed | `counters.S` case 6, 24 of 25 | `csr_minstret` | clock 7 |
| minstret has 32 bits | 1 of 13 | `counters.S` case 4, 25 of 25 | `csr_minstret` | clock 7 |
| a write to minstreth is lost | 1 of 13 | `counters.S` case 4, 25 of 25 | `csr_minstret` | clock 6 |
| mcycle has 32 bits | missed | `counters.S` case 10, 25 of 25 | `csr_mcycle` | clock 7 |
| mcycle counts instructions | missed | `counters.S` case 9, 25 of 25 | `csr_mcycle` | clock 7 |
| trapped load still writes rd | 1 of 13 | `traps.S` case 5, 25 of 25 | `trap_quiet` | clock 5 |
| stall beats a trap | missed | `traps.S` case 24, 12 of 25 | `pc_fwd` | clock 8 |
| CSRRS with x0 counts as a write | 13 of 13 | `traps.S` no end, 25 of 25 | `trap_when` | clock 5 |
| EX acts again in every clock of a wait | missed | `traps.S` no end, 23 of 25 | `csr_mscratch` | clock 7 |

- All 43 are caught in simulation, and all 42 that were tried with the formal rules. `stall beats a trap` breaks no trap rule, only the next pc. The `pc_fwd` check of the next section finds it.
- `rv32mi` misses 29. It has no test of access faults and only one of `minstret`. It accepts a 0 in `mtval`, its start-up code treats every kind of `ecall` the same, and it never looks at `MIE` after a trap.
- The bugs around a stall or a wait fail only some of the 25 runs, because the waits must fall in the right clock. The solver picks the waits itself.

### Interrupts

With `IRQ = 1` the core has one interrupt, the machine external one. The computer with CAN uses it ([CAN.md](CAN.md)). `IRQ` is 0 by default. Then the small computer of [SOC.md](SOC.md) has the same size and the same clock speed as before, to the last digit. Only the LUT4 count of the bare core moved, by 2 to 60 in either direction. It has one more pin now, unused, and yosys maps it a little differently. So do not read much into differences of that size.

It works like a trap and is taken in EX. The instruction there has done nothing yet. It is thrown away with the two younger ones, `mepc` points to it, and it runs after `mret`. The two older ones, in MEM and WB, complete. So a store that already went out is never repeated.

Everything in this section is simulation and bounded search, no proof. The rule to check is simple: **the program must not notice the interrupt.**

| What | Result | Command |
|---|---|---|
| Sweep: `sw/irq.S`, once for every clock of its run, with the interrupt in that clock. `LOAD_USE` 1 and 2, block RAM timing and two kinds of random waits | all 5,501 runs end as the undisturbed one, and every instruction in between is the same. The interrupt was taken in 5,444 of them. In the other 57 it came at the end, when the program had switched interrupts off | `make irq` |
| Random programs with interrupts at random times, against Spike, which gets none. `LOAD_USE` 1 and 2, with and without waits | 500 of 500 programs match in each of the four settings, with 118,638 to 205,805 interrupts in each | `make irq N=500` |
| Planted interrupt bugs in simulation | 21 of 21 caught: 21 by the sweep, 18 by the random programs | `make irq-bugs` |
| The older tests on the core with `IRQ = 1` and a quiet line | 43 of 43 `rv32ui`, 13 of 13 `rv32mi`, and the 74 directed cases in 25 of 25 runs, for `LOAD_USE` 1 and 2 | `make irq-old` |
| Bounded formal check with an interrupt line that does what the solver likes | no counterexample. 47 checks and 15 rules for traps and CSRs, for `LOAD_USE` 1 and 2: up to clock 15 with memories that wait, up to 25 with block RAM timing. The slow ones stop earlier, at the same clocks as without the interrupt | `make formal-irq formal-ram-irq formal-traps-irq formal-traps-ram-irq`, and with `-lu2` |
| Planted interrupt bugs in the formal check | 21 of 21 caught, with `LOAD_USE` 1 and with 2 | `make formal-irq-bugs formal-irq-bugs-lu2` |

**How the simulation compares.** `tools/irq.py` takes the instructions of the interrupt handler out of the list of finished instructions. What is left must be the undisturbed run: the same instructions in the same order, with the same results, addresses and data. The sweep also compares all registers, `mstatus`, `mie`, `mtvec`, `mscratch` and the data memory at the end. The memory must have seen each load and store once. The tool also checks that an interrupt comes only when `mstatus` and `mie` allow it, that it comes at the first instruction where it can, and what the handler reads in `mepc`, `mcause`, `mtval`, `mstatus` and `mip`.

Each planted bug was tried with `LOAD_USE = 2` in simulation, and with 1 and 2 in the formal check, where the clocks were the same.

| Planted bug | Sweep, first clock that shows it | Random programs | Formal check | Counterexample |
|---|---|---|---|---|
| mepc is the pc behind the interrupted one | clock 0 | 20 of 20 | `csr_mepc` | clock 11 |
| the interrupted store still goes out | clock 19 | 17 of 20 | `bus_dmem` | clock 10 |
| the interrupted load still goes out | clock 15 | 20 of 20 | `bus_dmem` | clock 10 |
| the interrupted instruction still writes rd | clock 13 | 19 of 20 | `reg` | clock 10 |
| the interrupted CSR write still happens | clock 88 | 16 of 20 | `csr_mscratch` | clock 11 |
| the interrupted write to minstret or mie happens | clock 360 | 1 of 20 | `csr_minstret` | clock 11 |
| a jump wins over the interrupt | clock 35 | 19 of 20 | `irq_when` | clock 10 |
| an MRET wins over the interrupt: the pc | clock 380 | missed | `irq_when` | clock 11 |
| an MRET wins over the interrupt: the CSRs | clock 380 | missed | `csr_mstatus` | clock 11 |
| the instruction behind the interrupted one runs | clock 0 | 20 of 20 | `irq_when` | clock 8 |
| mstatus.MIE is ignored | clock 0 | 20 of 20 | `irq_when` | clock 9 |
| mie.MEIE is ignored | clock 361 | 8 of 20 | `irq_when` | clock 9 |
| switching interrupts off works one clock late | clock 0 | 17 of 20 | `irq_when` | clock 11 |
| an interrupt acts in every clock of a wait | clock 119, with waits | 6 of 20 | `csr_mstatus` | clock 9 |
| an interrupt has to wait for a load-use stall | clock 15 | 14 of 20 | `irq_when`, block RAM timing | clock 7 |
| mcause has no interrupt bit | clock 0 | 20 of 20 | `csr_mcause` | clock 11 |
| mcause comes from the interrupted instruction | clock 0 | 20 of 20 | `csr_mcause` | clock 11 |
| mtval comes from the interrupted instruction | clock 12 | 20 of 20 | `csr_mtval` | clock 11 |
| mip does not show the interrupt | clock 0 | 20 of 20 | `csr_mip`, block RAM timing | clock 5 |
| the interrupted instruction counts as retired | clock 0 | missed | `csr_minstret` | clock 11 |
| an interrupt leaves interrupts on | clock 0 | 20 of 20 | `csr_mstatus` | clock 11 |

Many of these are caught by the checks on the list, not by a wrong result at the end. `an interrupt has to wait for a load-use stall` breaks nothing, it only makes the interrupt late. The random programs miss three bugs. They do not read `minstret`, and they use `mret` only in the trap handler, where interrupts are off. The sweep has an `mret` with interrupts on, and exactly one of its clocks shows each `mret` bug. That case has one catch: an interrupt writes over `mepc`, so the handler sends the program back to the lines that set it. The tool takes the lines that ran twice out, after checking that they are the ones just before the interrupt.

**What the formal rules say.** `rvfi_intr` marks the first instruction of the handler. The instruction that gave way is not reported.

- `csr_mepc`: `mepc` is the pc where the program would have gone on. `trap_next`: `mret` goes there. Together: nothing is skipped and nothing runs twice.
- `irq_when`: an interrupt comes only when it is allowed, and goes to `mtvec`. With block RAM timing also: exactly when the line is up, never late and never lost.
- `reg`, `bus_dmem` and the CSR rules: the instruction that gave way wrote no register, no memory and no CSR. For the memory there is a new rule: every access that the memory takes belongs to a reported instruction, once.
- `liveness`: the next instruction finishes at most 6 clocks later, not 3, because it may have to give way.

**What they do not say.** The depths are those of the tables above and below, so nothing about later clocks. With waits they do not say that an interrupt comes in time, only that it is correct when it comes. `mip` is checked against the line only with block RAM timing. `pc_fwd` does not compare the first pc of an interrupt handler; `irq_when` does. The rules have the same author as the core. No outside reference took an interrupt here: Spike runs the same programs without one.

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
| `bus_dmem` | a load sees the older stores, and nothing else writes. Our own additions: a trapped instruction writes no memory and no register, the memory sees each access of a finished instruction once and no other, and the data memory never sees an address that does not exist | 5 to 25 | no counterexample |
| `pc_bwd`, `causal`, `unique` | instructions finish once and in order | 5 or 8 to 25 | no counterexample, but see below |
| `cover` | ten finished instructions, a right guess of the predictor and a trap with its handler all fit in 15 clocks | 15 | all reached |

With waits (`make formal`) the same 47 checks run from clock 5 to 15, `reg` to 14.

From the CI run of 24 Dec 2026 (UTC): 500 solver runs with waits and 954 with block RAM timing, yosys 0.72 and bitwuzla 0.9.1. These checks found no bug in the core.

`make formal-bugs` shows that the checks can fail. It tries one clock after the other, with waits, until the solver finds a counterexample. 22 of the bugs come from the list of 38 above, 12 are the memory handshake bugs of [SOC.md](SOC.md) and 6 are new. 16 of the list of 38 were not tried.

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
- Reset is held for one clock and never used again. `make reset` tries a second one in simulation. The registers start with any value.
- `pc_bwd`, `causal` and `unique` are made for cores that finish instructions out of order. This core has one exit and a counter there, so they can hardly fail. The last row of the table shows it for `pc_bwd`. No bug was planted for the other two.
- The RVFI port has the same author as the core. If it reports something wrong, a check can miss a bug.

### Clocks per instruction

![Where the clocks go in six C programs](docs/img/cpi.svg)

| Program | Instructions | Clocks | CPI | Load-use | Flush |
|---|---|---|---|---|---|
| copy | 7,746 | 7,771 | 1.00 | 0.00 | 0.00 |
| crc32 | 15,411 | 15,936 | 1.03 | 0.00 | 0.03 |
| list | 11,505 | 11,562 | 1.00 | 0.00 | 0.00 |
| matmul | 22,792 | 24,005 | 1.05 | 0.00 | 0.05 |
| sieve | 31,580 | 34,447 | 1.09 | 0.06 | 0.03 |
| sort | 13,377 | 16,979 | 1.27 | 0.15 | 0.12 |

`make programs` prints this. Every program is also compared with Spike. The numbers are for block RAM: always ready, answer in the next clock. Per instruction they are the same as for the first version of this core, which needed memory that answers in the same clock. Slower memory costs more.

## Run it

Linux on x86-64. Needs `make`, `git`, `curl`, `iverilog`, `yosys`, `python3`, a C++ compiler and `dtc` (Ubuntu: `sudo apt install make git curl iverilog yosys device-tree-compiler python3 g++`). Some command blocks have `#` comments. In zsh, the Mac's shell, run `setopt interactivecomments` first, or leave the comments off.

```sh
make demo             # the small computer end to end, see Try it
make setup            # once: compiler, riscv-tests and Spike into deps/ (about 5 GB, Spike takes minutes to build)
make tests            # the official riscv-tests
make random N=1000    # random programs against Spike, with coverage
make shrink SEED=7    # cut the failure of random program 7 down to a few lines
make shrink-bugs      # the same for each of the 50 planted bugs
make shrink-pairs     # two planted bugs at once: does the short program show the same one? About 50 minutes
make programs         # CPI of six C programs
make mutants          # 50 planted bugs
make traps            # rv32mi, the directed tests, all CSR addresses
make trap-bugs        # 43 planted trap bugs
make reset            # a second reset, with a memory that has a queue
make synth            # yosys cell counts
make formal           # bounded formal check. Needs sby, yosys and bitwuzla, not `make setup`
make formal-bugs      # 41 planted bug runs for the formal check
make formal-traps     # the trap and CSR rules. formal-traps-ram: block RAM timing
make formal-trap-bugs # 42 planted trap bugs for them
make irq N=500        # an interrupt at every clock of a program, then random programs
make irq-bugs         # 21 planted interrupt bugs
make irq-old          # the older tests on the core with IRQ = 1
make formal-irq       # the formal checks with a free interrupt line. Also formal-ram-irq, formal-traps-irq,
                      # formal-traps-ram-irq and formal-irq-bugs, and each with -lu2 behind it for LOAD_USE = 2
make soc              # the small computer in simulation, bad addresses, and 7 planted bugs
make plot             # draws the figures again (after make programs)
```

`make soc-gates` and `make timing` also need `pip install -r fpga/requirements.txt` (yosys and nextpnr, pinned versions). On Ubuntu, make the virtual environment first: `sudo apt install python3-venv`, `python3 -m venv ~/fpgaenv`, `. ~/fpgaenv/bin/activate`.

The formal targets need `sby` and `bitwuzla`, which the `apt` line above does not install. Both are in the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases): unpack it and put its `bin` folder on `PATH`. CI uses the release of 2026-12-23 ([riscv-formal.yml](../.github/workflows/riscv-formal.yml)).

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
| `tools/shrink.py`, `tools/test_shrink.py` | cuts a failing random program down, and tests of its rules |
| `tools/formal.py` | runs riscv-formal on the core and on planted bugs |
| `formal/checks.cfg`, `formal/wrapper.sv` | which checks run, and the core with free memories around it |
| `formal/traps.sv` | the trap and CSR rules, with their own copy of the CSRs |
| `formal/map.sv` | the addresses that exist, for the formal checks |
| `sw/traps.S`, `sw/counters.S`, `sw/access.S` | the directed tests of traps, counters and access faults |
| `tools/traps.py` | runs them and `rv32mi`, and compares all CSR addresses with Spike |
| `sw/irq.S`, `tools/irq.py` | the program that is interrupted at every clock, and the comparison |
| `tools/reset.py` | a second reset in the middle of a run |
| `sw/soc/early.c`, `sw/soc/faults.c`, `tb/tb_faults.v` | a trap without a handler, and bad addresses, on the small computer |
| `fpga/core_pins.v` | registers around the core, only for the timing tool |
| `sw/misaligned.S` | trap handler that does misaligned loads and stores in software |

## Limits

- One unanswered request per memory port. No caches, no standard bus.
- The predictor has 16 entries, direct mapped, with no return address stack and no global history. A return from a function called in two places is often guessed wrong. Only one size was measured.
- The timing model and the predictor have the same author. It is a second implementation, not an outside reference.
- RV32I with `Zicsr` and `Zifencei`, machine mode only. No M or C extension.
- One interrupt line, and only with `IRQ = 1`. No timer or software interrupt, no priorities, no nesting unless the handler builds it itself. The line must be in step with the clock: the core has no synchronizer for it. It must stay up until the program has dealt with the cause.
- An interrupt waits while the data memory makes the core wait. A store to a busy serial port can hold it up for 1,040 clocks.
- The machine-mode registers that the specification requires are there. The 29 event counters read 0, which it allows. `mie` and `mip` read 0 with `IRQ = 0`. Not there, and optional: `mcountinhibit`, memory protection, debug triggers, and `cycle` and `instret` (the Zicntr extension). The specification also wants a memory-mapped timer, `mtime`, from the platform. The small computer has none. Nobody certified anything here. `mtvec` has one mode only: every trap goes to one address.
- `mtval` holds the whole 32-bit word of an illegal instruction, also when its low two bits mark a 16-bit instruction. Spike keeps only the 16 bits there. The random programs use such words only with zeros above.
- The memory must be reset with the core, or the reset must last until the slowest read is answered. The core cannot notice when this rule is broken. `make reset` shows what happens then.
- The core traps on misaligned loads and stores. The official test `ma_data` passes with the software handler above, which is linked in for that test only.
- Spike is compared after the run, from two logs. It is the same check as lockstep, but it does not stop the simulation at the first difference.
- The formal checks are bounded: 15 clocks after reset with waits, 25 with block RAM timing. The register check stops at 14 and 18. They are no proof either.
- The formal checks run with `LOAD_USE = 1`, the default of the core, and with `LOAD_USE = 2`, which the computer with CAN ([CAN.md](CAN.md)) uses (`make formal-lu2` and the other `-lu2` targets). Both are bounded searches to the same depths, not proofs. One planted bug, "EX acts again in every clock of a wait", is found by `pc_fwd` at 1 but not at 2, where it does not change the order of finished instructions. The CSR checks find it at both.
- Random tests and coverage are not proof, and the coverage list was written by the author of the core.
- Cell counts are a mapping estimate from yosys. The clock speed is an estimate from nextpnr. See the limits in [SOC.md](SOC.md).
