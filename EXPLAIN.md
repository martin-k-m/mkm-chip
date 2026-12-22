# Explain it: rtl-uart

How to read this repository in 20 minutes, and what to say about it. Everything below is about simulation. Nothing ran on hardware.

## What a UART frame looks like

The line idles high. A frame is one start bit (low), eight data bits with the least significant bit first, and one stop bit (high). With `CLKS_PER_BIT = 16` each bit lasts 16 clock cycles. There is no clock wire: both sides agree on the bit time, and the receiver finds the timing from the falling edge of the start bit.

```
idle  start  d0  d1  d2  d3  d4  d5  d6  d7  stop  idle
 1      0    x   x   x   x   x   x   x   x    1     1
```

## The transmitter (`rtl/uart_tx.v`)

A four-state machine: IDLE, START, DATA, STOP. A counter counts clock cycles inside a bit, and when it reaches `CLKS_PER_BIT - 1` the machine moves to the next bit. In DATA a 3-bit index picks which bit of the saved byte is on the line.

- **Handshake.** `valid` and `ready`. The byte is taken on the clock edge where both are 1. `ready` is high only in IDLE, so a byte offered while busy is not taken. This is the usual "valid/ready" rule: the sender holds `valid` until the receiver of the data says `ready`.
- **The byte is copied** into `shift` when taken, so the caller may change `data` right after.
- **Back to back.** `ready` comes back at the end of the stop bit, and the next byte is taken one clock later. So frames are 10 bit times plus one clock apart, not exactly 10 (drill 4 fixes that).

## The receiver (`rtl/uart_rx.v`)

States IDLE, START, DATA, STOP.

1. **Synchronizer.** The `rx` wire comes from another clock domain (or a pin), so it can change right at a clock edge. Two flip-flops in a row (`sync0`, `sync1`) give a metastable first flop time to settle. The price is a 2-clock delay. A simulation cannot show metastability, so the testbench cannot tell whether the two flops are there (the mutation check lists that as the one expected miss).
2. **Start.** IDLE waits for `sync1` to go low. START waits `CLKS_PER_BIT / 2` clocks and looks again. If the line is high again it was a glitch, so go back to IDLE with no byte and no error. Because the half-bit wait is counted from when the late view shows the edge, the look lands in the middle of the start bit.
3. **Data.** DATA waits one full bit time and samples, eight times. Sampling in the middle of a bit gives the most room for a sender whose clock is a little off.
4. **Stop.** One bit time later it samples the stop bit. High: `valid` for one clock and the byte on `data`. Low: `frame_err` for one clock and no byte. Then back to IDLE, which can already see the next start bit.

**How much clock error is allowed?** The last sample (the stop bit) is taken 9.5 bit times after the start edge. If the sender's bit is `w` clocks and the receiver counts `CPB`, the stop sample drifts by about `9.5 * (CPB - w)` clocks and must stay inside the bit: `9.5 * |CPB - w| < w / 2`, about 5 %. The sweep in the testbench measured -6 % to +6 % at 100 clocks per bit, which fits (the model counts whole clocks and the sample point has a bit of margin).

## The testbench (`tb/tb_uart.v`)

- **Reset, then a task per test.** Each test calls `reset_dut` first so tests do not depend on each other.
- **`check(cond, text)`** counts checks and prints `FAIL ...` lines. The run ends with `ALL PASSED n checks` or `FAILED k of n checks`. `make sim` fails unless every bit width prints `ALL PASSED`.
- **tx waveform without the receiver.** The test samples the transmitter's line itself (middle of each bit) so a bug in the receiver cannot hide a bug in the transmitter, and the reverse.
- **All 256 byte values** go tx to rx. **Back to back** frames. **Framing error** (stop bit low) and recovery. **Glitch** shorter than half a bit. **Reset in the middle of a frame.** **Clock tolerance** sweep that also prints how wide the accepted range is.
- It runs at 4, 8, 16 and 100 clocks per bit because off-by-one bugs in a counter show at small widths, and tolerance shows at large ones.

## The mutation check (`tools/mutation-check.py`)

12 deliberate bugs (read the bits MSB first, ignore the stop bit, no glitch filter, sample at the end of the bit, a framing error is never flagged, only 7 data bits, reset ignored, stop bit low, start bit high, always ready, data bits one clock too long, no input synchronizer). 11 make `make sim` fail. The synchronizer one cannot, by the nature of simulation. These are bugs chosen by hand: "caught" means the testbench is sensitive to these mistakes, not to all mistakes.

## Questions to be able to answer

1. Why two flip-flops on `rx`? (Metastability; the cost is 2 clocks of delay.)
2. Why sample in the middle of the bit? (Most room for clock error on both sides.)
3. What is the false-start filter for, and what does it cost? (Rejects glitches; costs nothing in time because the half-bit look is needed anyway.)
4. How wrong can the sender's clock be? (About 5 %: the 10th bit is sampled 9.5 bit times in.)
5. Why does `ready` only go high in IDLE, and what happens if `valid` is held high? (A byte is taken only when both are 1; if `valid` stays high the next byte goes out right after.)
6. What does the receiver do after a framing error? (One `frame_err`, no byte, back to IDLE. A line stuck low keeps producing errors: drill 1.)
7. Why is the counter `$clog2(CLKS_PER_BIT)` bits wide and not 32? (Fewer flip-flops: 89 cells instead of 282 for the transmitter.)
8. What can the testbench not tell you? (Metastability, real timing, glitches shorter than a clock, noise on a real wire, anything about a real pin or a chip.)
