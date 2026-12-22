# rtl-uart

A small 8N1 UART (transmitter and receiver) in Verilog, with a self-checking testbench, a mutation check and a synthesis check. Written to learn digital design and to be able to explain every line.

**Everything here ran in simulation (Icarus Verilog) and in yosys. Nothing was put on an FPGA, a chip or a board, and no real serial port was connected.** See [docs/LIMITS.md](docs/LIMITS.md).

AI help: this was written with Claude Code (Sonnet 5.5) as a coding assistant. Read [EXPLAIN.md](EXPLAIN.md) to follow the design and [docs/DRILLS.md](docs/DRILLS.md) for five small changes to make by hand.

## What is in it

| File | What |
|---|---|
| `rtl/uart_tx.v` | transmitter: valid/ready handshake, start bit, 8 data bits LSB first, stop bit |
| `rtl/uart_rx.v` | receiver: two-flop input synchronizer, half-bit false-start filter, mid-bit sampling, framing error flag |
| `tb/tb_uart.v` | testbench: waveform check without the receiver, all 256 byte values, framing error and recovery, glitch rejection, back-to-back frames, reset in the middle of a frame, clock tolerance sweep |
| `tools/mutation-check.py` | plants 12 deliberate bugs one at a time and checks the testbench fails |
| `Makefile` | `make sim`, `make synth`, `make mutation`, `make wave` |

## Run it

Needs `make`, `iverilog` and `yosys` (Ubuntu: `sudo apt install iverilog yosys`).

```sh
make sim         # four bit widths: 4, 8, 16 and 100 clocks per bit
make synth       # yosys: cell counts, no latches
make mutation    # 12 planted bugs
make wave        # writes build/uart.vcd for a waveform viewer (GTKWave)
```

## Results (one run on 22 Dec 2026, Icarus Verilog and yosys on Ubuntu under WSL2)

| What | Result |
|---|---|
| `make sim` | all four bit widths pass: 42 checks at 4, 8 and 16 clocks per bit, 48 at 100 |
| Clock tolerance of the receiver (sweep in simulation, 100 clocks per bit) | reads the byte right for sender bit widths of 94 to 106 clocks (-6 % to +6 %) |
| `make mutation` | 11 of 11 real bugs caught; the 12th (remove the input synchronizer) is not caught, as expected: simulation has no metastability |
| `make synth` | no latches; generic cells: 89 (tx), 186 (rx); yosys iCE40 mapping estimate: tx 35 LUT4 and 20 flip-flops, rx 55 LUT4 and 31 flip-flops. This is an estimate with no place and route, no timing and no chip |
