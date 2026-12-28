# mkm-chip

A five-stage RISC-V (RV32I) core, a UART, a clock-crossing FIFO and a register generator in Verilog and SystemVerilog, checked by testbenches that must catch planted bugs.

**Nothing here has run on an FPGA, a chip or a board.** It ran in simulation (Icarus Verilog), in yosys and in formal solvers. See [docs/LIMITS.md](docs/LIMITS.md).

## Short demo

A small program runs on the RISC-V computer in simulation, then on its synthesized iCE40 netlist. Nothing runs on hardware.

```sh
git clone https://github.com/martin-k-m/mkm-chip && cd mkm-chip/riscv
sudo apt update                                  # Ubuntu
sudo apt install make python3 iverilog yosys     # Ubuntu
make demo
```

The demo took 75 seconds on a laptop under WSL2 (25 Dec 2026, `main`, install not counted) without `nextpnr-ice40`, which means that place and route was skipped. With it, and the pinned tools of `fpga/requirements.txt`, the first run took 3 minutes 11 seconds. More in [riscv/README.md](riscv/README.md#try-it).

## Summary

**1. [riscv](riscv/): a five-stage RV32I processor** with forwarding, a load-use stall, a branch predictor and traps. Commands run in `riscv/`.

- 43 of 43 official `rv32ui` tests pass: `make tests` (in `riscv/`, after `make setup` once)
- 1,000 random programs, 1.3 million instructions, match the reference simulator Spike: `make random N=1000`
- A solver finds no program that breaks one of the 37 RV32I instructions in the first 15 clocks after reset with memories that wait as they like, or 25 with block RAM timing. This is a bounded search with riscv-formal, not a proof: `make formal formal-ram`
- Traps and CSRs: 13 of 13 official `rv32mi` tests that fit this core, three directed tests, all 4,096 CSR addresses compared with Spike, and 12 formal rules with no counterexample in the first 15 clocks with waits, or 25 with block RAM timing (fewer for the two counters). Also bounded, not a proof. 43 of 43 planted trap bugs are caught in simulation, and all 42 that were tried in the formal check: `make traps trap-bugs formal-traps formal-traps-ram formal-trap-bugs`
- Planted bugs in simulation: 50 of 50 caught (`make mutants`). In the formal check: 34 of those 50 were tried and 32 caught, and 6 new ones were all caught. The other 16 were not tried there (`make formal-bugs`)
- It also sits in a small computer with block RAM and a serial port, placed and routed for an iCE40 FPGA: 12.4 MHz, a tool estimate for a 12 MHz board, and 12.03 for the slowest of 10 placements (with Ubuntu 24.04's own tools the estimate is 11.7 MHz, below it). No board was used. The same tools say what the predictor and forwarding cost: `make timing`, [the table](riscv/README.md#what-the-predictor-and-forwarding-cost)
- A static timing report takes the slowest path of the core apart, arc by arc, with its setup slack: `make sta`, [TIMING.md](riscv/TIMING.md)

**2. UART and asynchronous FIFO** (this folder): a serial port, and a FIFO between two clocks.

- The FIFO's safety properties hold for any number of steps at depth 4 and 16, by induction, under the assumptions below: `make formal`
- 80,000 words crossed the two clocks in order, at 100 pairs of clock periods: `make fifo-sim`
- The FIFO with the transmitter behind it: a byte that goes in comes out on the pin once, in order and unchanged, for any number of steps. By induction, for four sizes: `make formal-top`. Pages with interview questions: [proof](docs/checks/fifo-top-proof.md), [covers](docs/checks/fifo-covers.md), [coverage](docs/checks/fifo-coverage.md)
- The UART receiver gets every byte from a sender with another baud rate, once and with no framing error, for any number of bytes. By induction. At 100 clocks per bit each sender bit may last 96 to 105 clocks. With 95 or 106 and no pause between frames it fails. At 8 and 16 clocks per bit there is no room, so only the nominal bit length is proved: `make formal-rx formal-rx-limits` ([what it proves](docs/checks/uart-rx-proof.md))
- [SystemVerilog assertions](tb/sv/) bound into the FIFO, run with Verilator. Each of the 14 fails for at least one planted bug: `make sva sva-bugs` (in this folder)

**3. [regforge](regforge/): a register generator.** One register map in; a register block (simple bus or AMBA APB), a C header and a testbench out. 74 of 74 planted bugs are caught: `make mutants`. Pages on its checks, with interview questions: [proof](regforge/docs/checks/formal.md), [reachability](regforge/docs/checks/reachability.md), [coverage](regforge/docs/checks/coverage.md). [uvm](uvm/) tests its APB block with a UVM-style testbench in Python.

**4. [can](can/): a CAN 2.0 node with arbitration, error frames and bus-off**, compared bit by bit with separate C and Python code and tested on one simulated bus with the OpenCores CAN core. It also sits in the small RISC-V computer: [two of them](riscv/CAN.md) exchange 4,095 byte messages over one simulated wire. That computer nearly fills the FPGA: 95 % of the logic cells and every block RAM, by a tool estimate. In simulation only.

**5. [memsel](memsel/): memory selection.** Picks the smallest SRAM macro arrangement that meets a speed limit and writes the Verilog wrapper. The macros are made up: `make -C memsel test`

**Not done:** no hardware, no cache, no interrupts. The formal checks of the processor are bounded and do not cover the setting that the computer with CAN uses (`LOAD_USE = 2`), and it does not have every machine-mode register. Metastability is not modelled, so a missing synchronizer is not caught. The planted bugs were chosen by the project. CI runs every check above. The numbers in this summary were compared with the CI logs of `main` at `08a239d` on 25 Dec 2026.

**AI help:** built with Claude Code (Sonnet 5.5, Sonnet 5.6 and Opus 5.6) as a coding assistant, the checks included. To follow the designs, read [EXPLAIN.md](EXPLAIN.md) and [riscv/EXPLAIN.md](riscv/EXPLAIN.md).

## What is in this folder

| File | What |
|---|---|
| `rtl/uart_tx.v` | transmitter: valid/ready handshake, start bit, 8 data bits LSB first, stop bit |
| `rtl/uart_rx.v` | receiver: two-flop input synchronizer, half-bit false-start filter, mid-bit sampling, framing error flag |
| `tb/tb_uart.v` | testbench: waveform check without the receiver, all 256 byte values, framing error and recovery, glitch rejection, back-to-back frames, reset in the middle of a frame, two clock tolerance sweeps with all 256 byte values (isolated and back-to-back frames) |
| `tools/mutation-check.py` | plants 13 deliberate bugs one at a time and checks the testbench fails |
| `rtl/async_fifo.v` | FIFO between two clocks: Gray-code pointers, two flip-flop synchronizers, full and empty flags |
| `rtl/uart_tx_fifo.v` | top module: bytes in on the system clock, through the FIFO, out of `uart_tx` on its own clock |
| `tb/tb_async_fifo.v` | random clock periods, phases and stalls; `+SKEW` adds a random wire delay to each crossing bit |
| `tb/tb_uart_tx_fifo.v` | 256 bytes through the top module into `uart_rx` |
| `tools/fifo_mutation_check.py` | plants 6 bugs in the FIFO, each run with and without wire delay |
| `tools/fifo_synth.py` | yosys cell and flip-flop counts, fails on latches |
| `tools/plot_fifo.py` | draws the figure below from a simulation |
| `formal/async_fifo_props.vh` | the formal properties of the FIFO, the clock and wire model, and the helper facts for induction |
| `tools/fifo_formal.py` | runs them with yosys, yosys-smtbmc and z3, on the design and on 9 planted bugs |
| `formal/uart_tx_fifo_props.vh`, `tools/uart_fifo_formal.py` | the same kind of check for `uart_tx_fifo`, from the input port to the pin, and 11 planted bugs |
| `tb/tb_uart_tx_fifo_random.v` | second testbench of the top module: random clocks, pauses, resets in the middle of traffic |
| `tb/fifo_cover.v`, `tools/fifo_coverage.py` | which cases each FIFO testbench reaches, and which none reaches |
| `formal/uart_rx_props.vh`, `tools/uart_rx_formal.py` | the receiver against a model of a sender with another baud rate, and 7 planted bugs |
| `tools/plot_formal.py` | draws the counterexample figure from `formal/binary-pointers-trace.json` |
| `tb/sv/` | SystemVerilog assertions and covers on the FIFO, their testbench and planted bugs ([README](tb/sv/README.md)) |
| `Makefile` | `make sim`, `make synth`, `make mutation`, `make wave`, `make fifo`, `make plot`, `make formal`, `make sva` |

## Run it

Use Linux: Ubuntu, or Ubuntu under WSL2 on Windows. Run these commands in the top folder of the clone (after the short demo, `cd ..` first).

Needs `make`, `iverilog`, `yosys` and `python3`. The formal checks also need `z3`. The older z3 in Ubuntu 24.04 is much slower on these questions, so take it from PyPI. The Python scripts use the standard library only.

```sh
sudo apt update
sudo apt install make git iverilog yosys python3 python3-venv
python3 -m venv ~/z3env
~/z3env/bin/pip install z3-solver==5.5.0.0
export PATH="$HOME/z3env/bin:$PATH"
```

The last three lines are only for the formal checks. Type the `export` line again in each new terminal. Some command blocks have `#` comments. In zsh, the Mac's shell, run `setopt interactivecomments` first, or leave the comments off.

```sh
make sim         # four bit widths: 4, 8, 16 and 100 clocks per bit
make synth       # yosys: cell counts, no latches
make mutation    # 13 planted bugs
make wave        # writes build/uart.vcd for a waveform viewer (GTKWave)

make fifo-sim       # FIFO at depth 4 and 16, with and without wire delay, then the top module
make fifo-mutation  # 6 planted bugs in the FIFO
make fifo-synth     # yosys: FIFO cell and flip-flop counts
make fifo-random    # second testbench of the top module
make fifo-coverage  # which cases the FIFO testbenches reach
make plot           # redraws docs/img/async-fifo.svg
make fifo           # fifo-sim, fifo-synth and fifo-mutation

make formal         # needs z3 too: bounded search, covers and induction on the FIFO
make formal-bugs    # 9 planted bugs: which ones give a counterexample
make formal-top     # induction on the FIFO with the transmitter (also: formal-top-covers, formal-top-bugs)
make formal-plot    # redraws docs/img/fifo-counterexample.svg from the saved trace
make formal-trace   # searches again and OVERWRITES the saved trace, formal/binary-pointers-trace.json
```

Another yosys or z3 may find another trace, and then `make formal-plot` stops with `not in the trace`. To get the saved one back: `git checkout formal/binary-pointers-trace.json`.

The SystemVerilog assertions need `verilator` 5.020 or newer and a C++ compiler (Ubuntu 24.04: `sudo apt install verilator g++`, see [tb/sv/README.md](tb/sv/README.md)):

```sh
make sva            # 14 assertions and 12 covers on the FIFO, depth 4 and 16
make sva-bugs       # 15 planted bugs: which assertion notices each one
make sva-practice   # checks your own three assertions in tb/sv/practice/my_props.sv
```

The static timing report of the RISC-V core can be printed from a saved place and route run, with only `make` and `python3`:

```sh
make -C riscv sta REPORT=fpga/sta_seed1.json   # the slowest path, arc by arc, with its slack
```

Without `REPORT=` it places and routes again, which needs the pinned yosys and nextpnr (`pip install -r riscv/fpga/requirements.txt` in a virtual environment). [riscv/TIMING.md](riscv/TIMING.md) explains the report.

**Some targets take long.** Times from the CI runs of 26 and 27 December 2026: `make mutation` 12 minutes, `make formal` 3, `make formal-top` 4 to 5. In `riscv/`: `make trap-bugs` 13, `make mutants` 25, `make timing` 29, and `make formal`, `formal-ram`, `formal-traps` and `formal-traps-ram` 12 to 23 each. Those last four also need `sby` and `bitwuzla` ([riscv/README.md](riscv/README.md#run-it)).

**On a Mac** (`brew install icarus-verilog yosys z3 verilator python`): CI runs `make sva`, `make sva-bugs`, the saved `sta` report above, and the `regforge/` build, tests, planted bugs, proofs and coverage on macOS. `make synth`, `make fifo-sim` and `make -C memsel demo` were also tried on one Mac (27 December, Icarus Verilog 13.0). The other targets at the top were not tried there. In `riscv/`, `make setup` fetches a compiler for x86-64 Linux, so `tests`, `random`, `traps`, `mutants` and the other targets that need it want Linux.

## UART results (one run on 22 Dec 2026, Icarus Verilog and yosys on Ubuntu under WSL2)

| What | Result |
|---|---|
| `make sim` | all four bit widths pass: 320 checks at 4 clocks per bit, 585 at 8 and 16, 584 at 100 |
| Clock tolerance, isolated frames (idle line after each frame; sweep in simulation, all 256 byte values, 100 clocks per bit, steps of 1 clock) | all 256 bytes right for sender bit widths of 95 to 105 clocks (-5 % to +5 %). At 94 and 106 clocks, 128 of 256 are wrong |
| Clock tolerance, back-to-back frames (no idle time, the same 256 bytes in one stream) | all 256 bytes right for 96 to 105 clocks (-4 % to +5 %). At 95 clocks 0 of 256 are right, with 182 framing errors |
| One low stop bit in back-to-back traffic (every byte value except 0, 100 clocks per bit) | only that frame is lost, and it gives one framing error (senders up to 2 % fast or slow; further off, see [limits](docs/LIMITS.md)). A break (low for a whole frame or longer) that starts on an idle line gives one framing error and no byte. You get one or two framing errors if it starts inside a byte, and a short one can leave a junk byte |
| `make mutation` | 12 of 12 real bugs caught; the 13th (remove the input synchronizer) is not caught, as expected: simulation has no metastability |
| `make synth` | no latches; generic cells: 89 (tx), 102 (rx); yosys iCE40 mapping estimate: tx 35 LUT4 and 20 flip-flops, rx 31 LUT4 and 24 flip-flops. This is an estimate with no place and route, no timing and no chip |

**Why back-to-back is narrower.** The receiver takes its last look, at the stop bit, about 950.5 clocks after the start edge. A sender with 95 clocks per bit has finished its frame after 950 clocks: an idle line is still high there, but with no gap the look lands in the next start bit and reports a framing error.

## The async FIFO (simulation only)

![One write crossing from the write clock to the read clock](docs/img/async-fifo.svg)

One run on 22 Dec 2026, Icarus Verilog 12.0 and yosys 0.52 on Ubuntu under WSL2. CI runs the same commands with yosys 0.33.

| What | Result | Command |
|---|---|---|
| Words through the FIFO | 80,000, each one once and in order (4 runs of 20,000: depth 4 and 16, zero delay and wire delay) | `make fifo-sim` |
| Clock pairs | 100 period pairs (3 fixed, 97 random), the same set in all 4 runs; write to read frequency ratio from 1:20 to 20:1; random phases and stalls | `make fifo-sim` |
| Through the top module | 256 bytes, in order | `make fifo-sim` |
| Planted bugs | 5 of 6 caught on all 5 seeds. A one flip-flop synchronizer is not caught: simulation has no metastability | `make fifo-mutation` |
| Binary pointers instead of Gray | passes with zero delay, fails with wire delay | `make fifo-mutation` |
| FIFO of 16 x 8 bits, yosys estimate | 389 generic cells, 168 flip-flops (128 are the memory). iCE40 mapping: 168 flip-flops and 158 LUT4 (135 LUT4 in CI) | `make fifo-synth` |

LUT counts depend on the yosys version. The same is true of `make synth` above: with yosys 0.33, CI prints 105 generic cells and 31 LUT4 for the receiver. No place and route and no timing analysis were run.

See [EXPLAIN.md](EXPLAIN.md#the-async-fifo) for how it works.

## Formal check of the FIFO

![A counterexample for binary pointers](docs/img/fifo-counterexample.svg)

What is checked are safety properties of the Verilog model, not a chip. A simulation tries some cases. Here a solver looks at every case the model allows: any order of the two clock edges, any requests, any data, and any arrival time of each pointer bit up to the next tick of the clock that sends it. The properties are in [formal/async_fifo_props.vh](formal/async_fifo_props.vh):

The reference counts words from the ports only (request and flag), not from signals inside the design.

- a write is never accepted when the FIFO holds its full depth, a read never when it holds nothing
- the number of stored words stays between 0 and the depth
- word number n comes out as word number n, with the same value (one word that the solver picks is followed)
- each Gray pointer changes at most one bit per step
- a full or empty flag that is no longer true is gone after three clock edges, once the other pointer has arrived

The numbers are from the CI run of 23 Dec 2026 with yosys 0.33 and z3 5.5.0. With yosys 0.52 some steps are counted one earlier. The figure was made with yosys 0.52. A step is one moment in which the clocks may move.

| What | Result | Command |
|---|---|---|
| Bounded search, depth 4 | no property broken in the first 18 steps. This says nothing about step 19 | `make formal` |
| Induction, depth 4 and depth 16 | base case (12 steps) and induction step (k = 4) both pass. So the properties hold for any number of steps, for these two sizes, 8 bit words and the assumptions below | `make formal` |
| Covers, depth 4 | full at step 12, empty again after full at step 19, both pointers wrapped at step 33 | `make formal` |

Assumptions: both resets are held for two edges of each clock and never used again. All bits of a pointer arrive before its own clock ticks again. The stored data has no wire delay: a word can be read correctly as soon as it is written. A flip-flop always gives a clean 0 or 1.

Planted bugs, `make formal-bugs`, depth 4. The one-bit rule is off, so a bug must show in what the FIFO does:

| Planted bug | All bits arrive at once | Bits arrive at different times |
|---|---|---|
| binary pointers instead of Gray | nothing in 18 steps | read from an empty FIFO, step 16 |
| full test inverts only the top bit | write into a full FIFO, step 13 | the same, step 13 |
| full flag one write late | write into a full FIFO, step 13 | the same, step 13 |
| empty flag one read late | read from an empty FIFO, step 14 | the same, step 14 |
| empty test ignores the top bit | empty flag stuck, step 26 (search started there) | the same, step 26 |
| full one word early | full flag stuck, step 18 | the same, step 18 |
| every A5 byte is dropped | empty flag stuck or write into a full FIFO, step 13 (the solver picks) | the same, step 13 |
| a read is sometimes ignored | wrong word, step 14 | the same, step 14 |
| one flip-flop synchronizer | not caught | not caught |

With the one-bit rule on, binary pointers are caught at step 8 even when all bits arrive at once. The one flip-flop synchronizer passes induction as well, so no longer search would find it. Metastability is not in the model. That bug needs a design rule or a clock domain crossing tool.
