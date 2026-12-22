# Limits: what this is not

**Everything here is simulation (Icarus Verilog, event driven, zero delay) and a yosys synthesis estimate. Nothing was put on an FPGA or a board. No real serial port, USB adapter or logic analyser was used.**

- **8N1 only.** No parity, no 5, 6, 7 or 9 data bits, no two stop bits, no break generation.
- **No baud rate generator.** Bit time is an integer number of clocks (`CLKS_PER_BIT`). A rate that is not an integer divisor of the clock (for example 115200 baud from a 100 MHz clock is 868.06 clocks) is rounded, which is 0.007 % error here but can be more at other clocks.
- **No FIFO, no flow control, no interrupt.** The receiver gives one byte as a one-clock pulse. A consumer that is not ready at that clock loses the byte. The transmitter takes one byte at a time.
- **Receiver sampling is a single sample per bit** at the middle. No majority vote over three samples (drill 4), so one noise spike at that clock flips a bit.
- **A line stuck low** (a break, or a cable pulled out with a pull-down) produces a framing error every 10 bit times; the receiver does not wait for the line to go high (drill 1). It also arms itself at reset even if the line is low (drill 5).
- **The input synchronizer is two flip-flops.** Whether that is enough depends on the clock and the chip. Simulation cannot show it.
- **Reset is synchronous and active high** and needs a clock. `ready` stays high during reset (drill 2).
- **Frames sent back to back are 10 bit times plus one clock apart** (drill 3), not exactly 10.
- **The testbench drives the receiver with bit widths from 70 % to 130 % of nominal and only checks +-3 %.** The measured +-6 % is a simulation result in whole clocks, not a guarantee for a real sender with jitter.
- **Synthesis numbers are a yosys estimate** (generic cells, and an iCE40 mapping without place and route). They are not timing closure, not a fit report and not a claim about any board. No constraints, no pins, no clock frequency was checked.
- **Tools:** Icarus Verilog and yosys on Linux (WSL2). Verilator and commercial simulators were not used. Another simulator may handle the testbench's race-prone spots (reading `ready` at a clock edge) differently; the testbench reads values before the non-blocking updates on purpose and says so in comments.
