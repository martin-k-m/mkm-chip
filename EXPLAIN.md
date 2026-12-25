# mkm-chip, explained

How the design and its checks work. Everything below is about simulation. Nothing ran on hardware.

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
- **Back to back.** `ready` comes back at the end of the stop bit, and the next byte is taken one clock later. So frames are 10 bit times plus one clock apart, not exactly 10.

## The receiver (`rtl/uart_rx.v`)

States IDLE, START, DATA, STOP.

1. **Synchronizer.** The `rx` wire comes from another clock domain (or a pin), so it can change right at a clock edge. Two flip-flops in a row (`sync0`, `sync1`) give a metastable first flop time to settle. The price is a 2-clock delay. A simulation cannot show metastability, so the testbench cannot tell whether the two flops are there (the mutation check lists that as the one expected miss).
2. **Start.** IDLE waits for `sync1` to go low. START waits `CLKS_PER_BIT / 2` clocks and looks again. If the line is high again it was a glitch, so go back to IDLE with no byte and no error. Because the half-bit wait is counted from when the late view shows the edge, the look lands in the middle of the start bit.
3. **Data.** DATA waits one full bit time and samples, eight times. Sampling in the middle of a bit gives the most room for a sender whose clock is a little off.
4. **Stop.** One bit time later it samples the stop bit. High: `valid` for one clock and the byte on `data`. Low: `frame_err` for one clock and no byte. Then back to IDLE, which can already see the next start bit. After a low stop bit there are two exceptions (`low_stop`). If all data bits were 0 too, it is a break, and IDLE waits for a high line first. If not, the next frame may follow with no gap. Then its start bit has no falling edge, so START checks that the line stays low for one more bit and goes on from there.

**One counter for all waits.** `left` counts down to the next look at the line, and every state loads it with its own wait. So one compare with 0 (`look`) serves all states. The data bits are shifted in, and `data` is the shift register itself. It holds the byte until the first data bit of the next frame, and it is only meaningful while `valid` is high.

**How much clock error is allowed?** The last sample (the stop bit) is taken 9.5 bit times after the start edge. If the sender's bit is `w` clocks and the receiver counts `CPB`, the stop sample drifts by about `9.5 * (CPB - w)` clocks and must stay inside the bit: `9.5 * |CPB - w| < w / 2`, about 5 %. The testbench sends all 256 byte values. At 100 clocks per bit, frames with idle time after them measured -5 % to +5 %, and back-to-back frames with no gap measured -4 % to +5 %. The receiver takes its last look, at the stop bit, about 950.5 clocks after the start edge. A sender with 95 clocks per bit has finished its frame after 950 clocks: an idle line is still high there, but with no gap the look lands in the next start bit and reports a framing error. One byte is not enough to measure this: 0xA6 alone still reads right at 6 %, because a late sample only matters when the next bit differs.

## The testbench (`tb/tb_uart.v`)

- **Reset, then a task per test.** Each test calls `reset_dut` first so tests do not depend on each other.
- **`check(cond, text)`** counts checks and prints `FAIL ...` lines. The run ends with `ALL PASSED n checks` or `FAILED k of n checks`. `make sim` fails unless every bit width prints `ALL PASSED`.
- **tx waveform without the receiver.** The test samples the transmitter's line itself (middle of each bit) so a bug in the receiver cannot hide a bug in the transmitter, and the reverse.
- **All 256 byte values** go tx to rx. **Back to back** frames. **Framing error** (stop bit low) and recovery. **Glitch** shorter than half a bit. **Reset in the middle of a frame.** **Clock tolerance** sweeps, one with idle time after each frame and one with no gap, that also print how wide the accepted range is.
- It runs at 4, 8, 16 and 100 clocks per bit because off-by-one bugs in a counter show at small widths, and tolerance shows at large ones.

## The mutation check (`tools/mutation-check.py`)

13 deliberate bugs (read the bits MSB first, ignore the stop bit, no glitch filter, sample at the end of the bit, a framing error is never flagged, only 7 data bits, reset ignored, stop bit low, start bit high, always ready, data bits one clock too long, stop bit sampled 12 clocks late at 100 clocks per bit, no input synchronizer). 12 make `make sim` fail. The synchronizer one cannot, by the nature of simulation. Only the back-to-back sweep notices the late stop sample. These are bugs chosen by hand: "caught" means the testbench is sensitive to these mistakes, not to all mistakes.

## The async FIFO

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

### What this does not show

No FPGA or chip. No static timing analysis. No real metastability: the simulator never produces it. The wire delay is a random model, not a layout. More in [docs/LIMITS.md](docs/LIMITS.md).

## The formal check of the FIFO

### What it is

The FIFO and its properties are turned into one large logic formula. A solver (z3) then looks for inputs that break a property. If it finds some, it returns them as a trace, called a counterexample. If it finds none, there are none within the model and the number of steps that were asked for.

Read `formal/async_fifo_props.vh` from top to bottom. `tools/fifo_formal.py` puts it inside a scratch copy of the module in `build/formal/`. The design file has no formal code in it.

### Two clocks

Time is a row of steps. In each step the solver may move the write clock, the read clock, both or neither. Nothing ties them together, so every ratio and every phase is included. The yosys command `clk2fflogic` does this: each flip-flop runs on the step and looks for an edge of its own clock.

### Late bits

The simulation showed that binary pointers pass when all bits arrive together, so the model needs bits that arrive at different times. In every step the solver picks which bits of a crossing pointer still show their old value. The one limit is that all bits have arrived when the sending clock ticks again. On a chip that limit is a timing constraint.

It matters that a bit can stay late over several edges of the reading clock. If it can be late for one step only, binary pointers pass the 18 step search.

### Following one word

Checking every word would need a second FIFO as a reference. Instead the solver picks one write. The properties remember its number and its value, and check that the read with the same number gives that value. The pick is free, so what holds for this word holds for each word.

The reference looks at the ports only. A word counts as written when `winc` is 1 and `wfull` is 0, and as read when `rinc` is 1 and `rempty` is 0. An earlier version used the design's own `do_write` and `do_read`. Then a design that quietly dropped a word also dropped it from the reference, and nothing was reported. Two planted bugs now guard against that.

### Bounded search and induction

**Bounded search** starts at the reset and looks at the first 18 steps. A bug that needs 19 steps is not seen.

**Induction** has no such limit. The base case is a bounded search from the start. The induction step asks: if all properties held for 4 steps in a row, starting anywhere, can the next step break one? If both pass, the properties hold for ever.

"Starting anywhere" includes states the FIFO can never be in, such as a read pointer ahead of the write pointer. The helper facts (section 6 of the file) rule those out. The main one is an order. Going from oldest to newest, the copies of the pointers are always: read pointer in flip-flop 2, in flip-flop 1, on the wires, the read pointer itself, then the write pointer in flip-flop 2, in flip-flop 1, on the wires, and the write pointer itself. All of them lie within one depth. The helpers are asserted like the other properties, so a wrong one would fail.

### Covers

If the assumptions contradicted each other, every property would pass and mean nothing. The covers ask for examples: the FIFO gets full, gets empty again, and both pointers wrap. The solver finds each one.

### The counterexample in the figure

With binary pointers, 1 to 2 is 001 to 010. The low bit arrives first and the wires show 000. The read side takes 000 through both flip-flops. It has read two words, so its own pointer is 2. That is not 000, so it concludes that there is more to read, and it reads a third word that nobody wrote. In Gray code the step is 001 to 011. One bit changes, so the wires show the old value or the new one.

### Two bugs that only waste time

An empty test that ignores the top pointer bit never gives a wrong word. It hides a word that is there. A full flag that rises one word early wastes a place. The first properties missed both. The rule that a wrong flag must go away after three edges catches them.

### What it cannot see

- **Metastability.** Every flip-flop in the model gives a clean 0 or 1 at once. With one synchronizer flip-flop the FIFO still passes, also with induction. The second one is there for a physical reason that this model leaves out.
- **Late data.** Only the pointer bits can be late in this model. The stored words cross to the read side with no wire delay. On a chip that path needs a timing constraint too.
- **Wires slower than one clock period**, a reset of one side only, or a reset in the middle of the work. The assumptions exclude them.
- **Other sizes.** Induction ran for depth 4 and 16 with 8 bit words.
- **The netlist and the chip.** This is about the Verilog source.
