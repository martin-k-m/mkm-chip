# Limits: what this is not

**Everything here is simulation (Icarus Verilog, event driven, zero delay), size and timing estimates by yosys and nextpnr, a formal check of the FIFO and bounded formal checks of the RISC-V core, its traps and CSRs included. Nothing was put on an FPGA or a board. No real serial port, USB adapter or logic analyser was used.**

- **8N1 only.** No parity, no 5, 6, 7 or 9 data bits, no two stop bits, no break generation.
- **No baud rate generator.** Bit time is an integer number of clocks (`CLKS_PER_BIT`). A rate that is not an integer divisor of the clock (for example 115200 baud from a 100 MHz clock is 868.06 clocks) is rounded, which is 0.007 % error here but can be more at other clocks.
- **No receive FIFO, no interrupt.** The receiver gives one byte as a one-clock pulse. A consumer that is not ready at that clock loses the byte. `uart_tx` takes one byte at a time; `uart_tx_fifo` puts a 16 byte FIFO in front of it.
- **Receiver sampling is a single sample per bit** at the middle. No majority vote over three samples, so one noise spike at that clock flips a bit.
- **A break** (the line is low for a whole frame or longer, or a cable is pulled out with a pull-down) produces one framing error and no byte. Then the receiver waits until the line is high again. It does arm itself at reset even if the line is low.
- **A low stop bit is guesswork.** With no gap, a low stop bit and the start bit of the next frame look the same as a line that is held low. No receiver can tell them apart. This one goes by the data bits:
  - Not all 0: it expects another frame. In back-to-back traffic only the bad frame is lost. The price: if the line really was held low from the middle of a byte and goes high again within the next frame, one junk byte comes out. If it stays low longer, there are two framing errors and no byte.
  - All 0: it takes it for a break. The price: a real byte 0 with a low stop bit and no gap behind it also costs the frames after it, until the receiver finds a start bit again. In simulation that was about 7 of the next 34 frames, and some junk bytes.
- **After a low stop bit with no gap there is no edge to measure from,** so clock errors add up over two frames. At 100 clocks per bit, in 200 random streams for each width, the next frame was read right for senders with 98 to 102 clocks (2 % fast to 2 % slow). At 97 and 103 clocks it can come out as a wrong byte.
- **The input synchronizer is two flip-flops.** Whether that is enough depends on the clock and the chip. Simulation cannot show it.
- **Reset is synchronous and active high** and needs a clock. `ready` stays high during reset.
- **`uart_tx` sends back-to-back frames 10 bit times plus one clock apart**, not exactly 10. The no-gap case is driven by the testbench itself.
- **The testbench drives the receiver with bit widths from at least 88 % to at least 112 % of nominal** (rounded outward to whole clocks: 3 to 5 at 4 clocks per bit, 7 to 9 at 8, 14 to 18 at 16, 88 to 112 at 100). At 100 clocks per bit, all 256 bytes were right from 95 to 105 clocks for isolated frames (idle line after each) and from 96 to 105 clocks for back-to-back frames (no gap). The receiver takes its last look, at the stop bit, about 950.5 clocks after the start edge. A sender with 95 clocks per bit has finished its frame after 950 clocks: an idle line is still high there, but with no gap the look lands in the next start bit and reports a framing error. At 4, 8 and 16 clocks per bit one clock is 6 % or more, and in both sweeps only the nominal width read all 256 bytes right. These are simulation results in whole clocks with one clock phase, not a guarantee for a real sender with jitter.
- **Synthesis numbers are a yosys estimate** (generic cells, and an iCE40 mapping without place and route). They are not timing closure, not a fit report and not a claim about any board. No constraints, no pins, no clock frequency was checked.
- **Tools:** Icarus Verilog and yosys on Linux (WSL2). Verilator and commercial simulators were not used. Another simulator may handle the testbench's race-prone spots (reading `ready` at a clock edge) differently; the testbench reads values before the non-blocking updates on purpose and says so in comments.
- **The CAN node in the RISC-V computer** has its limits in [riscv/CAN.md](../riscv/CAN.md#limits).
- **The UART inside the RISC-V computer** ([riscv/SOC.md](../riscv/SOC.md)) is the exception: that design was placed and routed for an iCE40 UP5K, with pins and a 12 MHz clock. Its timing, and that of the core alone, is an estimate by nextpnr. It was not on a board either. The limits of the core are in [riscv/README.md](../riscv/README.md#limits).

## The async FIFO

- **Simulation and a formal check only.** No FPGA, no chip, no static timing analysis, no clock domain crossing lint tool.
- **The formal check covers safety properties of the Verilog model.** Induction passes for depth 4 and 16 with 8 bit words. It assumes both resets are held together at the start, pointer bits that arrive within one period of the clock that sends them, stored data with no wire delay, and flip-flops that always give a clean 0 or 1. The bounded searches cover only the number of steps they name.
- **No real metastability.** The simulator never leaves a flip-flop between 0 and 1. A one flip-flop synchronizer passes every test here.
- **Wire delay is a model.** With `+SKEW` each bit of the two pointer buses gets a random delay shorter than one period of the clock that launches it. Real delays come from layout and need a timing constraint to stay inside that limit. This repository has no constraints.
- **Reset both sides together,** for a few cycles of each clock. Resetting only one side breaks the FIFO. There is no reset synchronizer: a real design must release each reset in step with its own clock.
- **Depth is a power of two, at least 4.**
- **The memory is read without a clock.** For the FIFO alone yosys builds it from flip-flops. Inside `uart_tx_fifo` it maps to one iCE40 block RAM. The mapped netlists were not simulated.
- **Nothing tells the tools these are synchronizers.** There is no attribute (such as `ASYNC_REG`) to keep the two flip-flops close together.
