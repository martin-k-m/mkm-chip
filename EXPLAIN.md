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

## If asked about the async FIFO

Everything here is simulation. Read `rtl/async_fifo.v` first. It is under 100 lines.

### The problem

The system clock and the UART clock have nothing to do with each other. A byte written on one must be read on the other. The FIFO holds the bytes: one clock writes the memory, the other reads it. The hard part is that each side must know how far the other side has got.

### Metastability

A flip-flop needs its input to hold still for a short time around the clock edge (setup and hold). A signal from another clock can change right in that window. Then the output can sit between 0 and 1, or settle late, for a time nobody can predict. Logic that reads it too early can see different values in different places. You cannot prevent this. You can only give it time to die out.

### Two flip-flop synchronizers

The crossing signal goes into one flip-flop on the receiving clock, and from there into a second one (`rtl/async_fifo.v:61-62` and `:87-88`). If the first one goes metastable, it has almost a whole clock period to settle before the second one looks. That makes a failure very unlikely, not impossible. The price is delay.

### Why Gray code

A synchronizer protects one bit. A pointer is several bits, and each bit has its own wire with its own delay. In binary, going from 3 to 4 changes three bits (00011 to 00100). A sample taken in the middle of that can catch some old and some new bits and read a number that was never there, such as 7 or 0. Gray code changes one bit per step (00010 to 00110). A sample in the middle gets the old pointer or the new one. Both are safe: an old pointer only makes the writer think the FIFO is fuller than it is, or the reader think it is emptier.

This holds only if all the bits of one step have arrived before the next step starts. So the wire delays must differ by less than one period of the clock that launches them. On a real chip that needs a timing constraint on these wires.

Gray from binary is one line: `g = b ^ (b >> 1)` (`:46` and `:73`).

### How full and empty are computed

Each pointer is one bit wider than the address. With 16 words the address is 4 bits and the pointer is 5. The low 4 bits pick the word. The extra bit counts laps.

- **Empty** (read side, `:75`): the next read pointer equals the write pointer, as the read side sees it. Same word, same lap.
- **Full** (write side, `:49`): the writer is exactly one lap ahead. In binary that is "top bit differs, the rest are equal". In Gray code it is "top two bits differ, the rest are equal", because of the way the Gray sequence mirrors itself halfway.

Both use the next pointer and are stored in a flip-flop (`:63` and `:89`), so a side's own write or read shows in its flag on the very next clock.

The flags are cautious, not exact. Each side sees the other pointer a few clocks late. Full can stay up after a word was read. Empty can stay up after a word was written. The error is never in the dangerous direction: the FIFO never says there is room when there is none, or that there is a word when there is none.

### Eight likely questions

1. **Why not wire the pointer straight to the other side?** It changes at any time relative to the other clock, so the flip-flops that read it can go metastable, and different bits can be read at different ages. (`rtl/async_fifo.v:37-38` are the only two buses that cross.)
2. **Why two flip-flops, and what does your test say about one?** The second gives the first a clock period to settle. More flip-flops lower the risk and add delay. My simulation cannot tell one from two: the planted one flip-flop bug passes (`tools/fifo_mutation_check.py:38`).
3. **Why Gray code? Is a synchronizer on each bit not enough?** No. Each bit would be safe on its own but they could be from different moments. One changing bit means any sample is a real pointer. (`rtl/async_fifo.v:46` and `:73`.)
4. **How do you tell full from empty when the addresses are equal?** By the extra pointer bit: same lap is empty, one lap apart is full. The depth is a power of two so that the Gray pointer also changes one bit when it wraps. (`:32-33`, `:49`, `:75`.)
5. **Can the flags be wrong?** They can be late to clear, by the crossing time. They are not late to set. The testbench checks both: no overflow or underflow (`tb/tb_async_fifo.v:104` and `:119`), and no flag stuck longer than the crossing takes (`:99` and `:115`).
6. **The data crosses clocks too. Why is it not synchronized?** A word is written into the memory on the same edge that moves the write pointer (`rtl/async_fifo.v:60` and `:68`). The reader looks only after that pointer has passed two flip-flops, so the word has been still for a while.
7. **How did you test the crossing?** A plain simulation moves all bits at once, so binary pointers pass it. The testbench can delay each bit by a different random time (`tb/tb_async_fifo.v:66-68`). Then binary pointers fail and Gray pointers pass.
8. **How deep must the FIFO be?** Deep enough for a burst: the words that arrive faster than they leave, plus room for the flags being late. If the writer is faster all the time, no depth is enough and you need back pressure, which is `ready` here (`rtl/uart_tx_fifo.v:27`).

### What this does not show

No FPGA or chip. No static timing analysis. No real metastability: the simulator never produces it. The wire delay is a random model, not a layout. More in [docs/LIMITS.md](docs/LIMITS.md).

### Five minute try-it

1. Run `make plot`, open `docs/img/async-fifo.svg`, and find the one Gray bit that changes.
2. Make the wires too slow, up to two clock periods instead of one:
   ```sh
   mkdir -p build
   iverilog -g2005-sv -Ptb_async_fifo.DELAY_PERIODS=2 -o build/slow rtl/async_fifo.v tb/tb_async_fifo.v
   vvp -n build/slow +SKEW
   ```
   It fails with overflows and wrong words. Say why: two pointer steps can be on the wires at once, so two bits can be half way.
3. Make the pointers binary. In `rtl/async_fifo.v` change line 46 to `wgray_next = wbin_next;`, line 73 to `rgray_next = rbin_next;`, and in line 49 invert only the top bit: `{~rgray_s2[AW], rgray_s2[AW-1:0]}`. Then:
   ```sh
   iverilog -g2005-sv -o build/t rtl/async_fifo.v tb/tb_async_fifo.v
   vvp -n build/t          # passes
   vvp -n build/t +SKEW    # fails
   ```
   Undo it with `git restore rtl/async_fifo.v`.

