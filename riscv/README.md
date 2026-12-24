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
| Bounded formal check with riscv-formal | no counterexample for the 37 RV32I instructions up to clock 15 after reset with memories that wait as they like, and up to clock 25 with block RAM timing. Of the 46 bugs above, 34 were tried here and 32 caught; 12 were not tried. 6 new ones were all caught. [Details](#bounded-formal-check) | `make formal`, `make formal-bugs` |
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

- CSR instructions and values, `mret`, `ecall`, `ebreak`, `fence`, `fence.i` and `wfi` have no check of their own. They can be anywhere in the history, so the register and pc checks see them. That a trap happens is checked for misaligned addresses and the all-zero word only. `mepc`, `mcause`, `mtval` and other illegal instructions are not checked.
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
make setup            # once: compiler, riscv-tests and Spike into deps/ (about 5 GB, Spike takes minutes to build)
make tests            # the official riscv-tests
make random N=1000    # random programs against Spike, with coverage
make programs         # CPI of six C programs
make mutants          # 46 planted bugs
make synth            # yosys cell counts
make formal           # bounded formal check. Needs sby, yosys and bitwuzla, not `make setup`
make formal-bugs      # 41 planted bug runs for the formal check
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
| `sw/misaligned.S` | trap handler that does misaligned loads and stores in software |

## Limits

- One unanswered request per memory port. No caches, no standard bus.
- The predictor has 16 entries, direct mapped, with no return address stack and no global history. A return from a function called in two places is often guessed wrong. Only one size was measured.
- The timing model and the predictor have the same author. It is a second implementation, not an outside reference.
- RV32I with `Zicsr` and `Zifencei`, machine mode only. No interrupts, no M or C extension.
- The core traps on misaligned loads and stores. The official test `ma_data` passes with the software handler above, which is linked in for that test only.
- Spike is compared after the run, from two logs. It is the same check as lockstep, but it does not stop the simulation at the first difference.
- The formal check is bounded: 15 clocks after reset with waits, 25 with block RAM timing (14 and 18 for the register check). It is no proof either.
- Random tests and coverage are not proof, and the coverage list was written by the author of the core.
- Cell counts are a mapping estimate from yosys. The clock speed is an estimate from nextpnr. See the limits in [SOC.md](SOC.md).
