# Check: the receiver against a sender with another baud rate

Built with Claude Code. Properties: [`formal/uart_rx_props.vh`](../../formal/uart_rx_props.vh). Script: [`tools/uart_rx_formal.py`](../../tools/uart_rx_formal.py).

## What it checks

Two UARTs never run at exactly the same speed. So how far off may the sender be?

A model sends frames to `uart_rx`. It keeps each bit on the line for `BIT_MIN` to `BIT_MAX` receiver clocks. The solver picks the length of every bit on its own, the bytes, and the pauses, with no pause as one choice.

| Property | In words |
|---|---|
| `one_byte_per_frame` | `valid` is high for exactly one clock per frame, a fixed time after the frame began, and at no other time |
| `right_byte` | in that clock `data` is the byte that was sent |
| `no_frame_error` | `frame_err` is never high |

## The range

The receiver takes its last sample `T = CLKS_PER_BIT / 2 + 9 * CLKS_PER_BIT` clocks into a frame. That sample must land in the stop bit.

- The sender is slow: the stop bit must have begun. `9 * BIT_MAX <= T`.
- The sender is fast: the frame must not be over. `10 * BIT_MIN > T`. This matters when the next frame follows with no pause. An idle line is high too, so the sample is still right there.

| Clocks per bit | Sender bit, clocks | About |
|---|---|---|
| 8 | 8 to 8 | no room |
| 16 | 16 to 16 | no room |
| 32 | 31 to 33 | 3 % |
| 100 | 96 to 105 | -4 % to +5 % |
| 868 | 825 to 916 | -5 % to +5.5 % |

868 is 115200 baud from a 100 MHz clock.

"No room" means that at 8 and 16 the proof covers only a sender with exactly the receiver's bit length.

## How to run it

```sh
make formal-rx         # the proof
make formal-rx-limits  # one clock outside the range must fail
make formal-rx-covers  # the interesting cases can happen
make formal-rx-bugs    # 7 planted bugs
```

Needs yosys, yosys-smtbmc and z3.

## Proved, and bounded

- **Proved for any number of clocks,** so for any number of frames: the three properties, by induction (k = 4, base case 12 steps), for the five sizes in the table.
- **Bounded:** the searches outside the range and for planted bugs look at two frames. They let a new frame start as soon as one can. The planted bugs are searched at 8 clocks per bit only.
- **The range cannot be wider:** with every bit one clock shorter or longer than the range, and no pause between frames, the solver finds a counterexample. Checked at 8, 16, 32 and 100, not at 868.

## What it assumes

- One reset, in the first clock. The line is idle then.
- Sender edges fall on receiver clocks. A real edge falls between two clocks. Its sampled bit lengths must still be inside the range, so a real sender needs a little more margin than the table shows. At 8 and 16 there is none: a sampled bit that is one clock off is already outside the proof.
- Every frame is good: a low start bit, eight data bits, a high stop bit.
- The line is clean. No noise.

## What it does not show

- Low stop bits, breaks and glitches. The simulation testbench tries those.
- Metastability in the two input flip-flops.
- Anything about a sender outside the range with uneven bits. Only some of those fail.

## Planted bugs

All 7 are caught. Two bugs that were tried are not, and are left out of the list:

- A data bit taken from `sync0` instead of `sync1` samples one clock late. That is still inside the bit for these senders.
- A stop bit that is not checked. The model never sends a low stop bit.

## Interview questions

**1. How much baud rate error can your receiver take?**
Count to the last sample. It is 9.5 bit times after the start edge and must land in the stop bit, which runs from 9 to 10 sender bit times. That gives about 5 % each way, less for the sync and sampling error. At 16 clocks per bit one clock is already 6 %, so there is no room in whole clocks.

**2. Why not only simulate the sweep?**
A sweep tries senders with one fixed speed. The proof lets every bit have its own length, so it covers jitter too, and every byte and pause.

**3. How do you know the assumptions do not forbid everything?**
The covers reach a frame with both a shortest and a longest bit, and two frames with no pause, at 100 clocks per bit. The planted bugs also give counterexamples.

**4. What are the helper facts?**
The receiver's state, counter and shift register as a function of the time in the sender's frame. For example, in the data bits `time + left = half a bit + (bit_idx + 1) * CLKS_PER_BIT`. They are asserted, so they are proved too.
