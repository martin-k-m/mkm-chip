# Check: every byte reaches the pin, by proof

Built with Claude Code. Properties: [`formal/uart_tx_fifo_props.vh`](../../formal/uart_tx_fifo_props.vh). Script: [`tools/uart_fifo_formal.py`](../../tools/uart_fifo_formal.py).

## What it checks

`uart_tx_fifo` takes bytes on one clock and sends them on a serial pin on another clock. A small monitor in the properties file reads the `tx` pin like a receiver would. The solver picks one byte to follow. What holds for a byte that can be any byte holds for all of them.

| Property | In words |
|---|---|
| `right_byte` | frame number n on the pin carries byte number n that was taken |
| `nothing_extra` | no frame starts unless a byte was taken for it |
| `room_for_all` | never more than DEPTH + 1 bytes inside (one is in the transmitter). More means a byte was accepted and lost |
| `ready_low_in_reset` | no byte is accepted during reset |
| `line_not_stuck` | a waiting byte starts within four `uart_clk` edges on an idle line, once the write pointer has arrived |
| `start_bit_low`, `data_bit_steady`, `stop_bit_high` | the shape of a frame |

The FIFO inside brings its own properties from `formal/async_fifo_props.vh`: no overflow, no underflow, flags not stuck.

## How to run it

```sh
make formal-top        # the proof, some minutes
make formal-top-bugs   # 11 planted bugs, some seconds
```

Needs yosys, yosys-smtbmc and z3.

## Proved, and bounded

- **Proved for any number of steps:** all properties above, by induction (k = 4, base case 12 steps). For FIFO depth 4 with 2, 4 and 16 clocks per bit, and depth 16 with 16 clocks per bit.
- **Bounded:** the search for planted bugs. It stops after 260 steps and uses one fixed clock pattern.

The induction needs helper facts, for example "the monitor is at the same bit as the transmitter". They are asserted too, not assumed. A wrong helper fact makes the proof fail. It cannot make it pass.

## What it assumes

- Both resets are held together for two edges of each clock at the start. They are never used again.
- A pointer bit arrives on the other side before the clock that sends it ticks again.
- Flip-flops always give a clean 0 or 1.
- Nothing about `valid`, `data`, or the order and speed of the two clocks.

## It can fail

Each planted bug is caught, and the script fails if the property named for it does not notice it. (For two bugs the expected name was corrected after the first run. One more bug was given a silent sender, because the busy one showed it as a wrong byte.) The checks inside the FIFO are switched off there, so the pin or `ready` alone must show the bug. Each of the eight properties catches at least one bug.

## What it does not show

- Other sizes. Each size is a separate proof.
- Metastability, wire delay on the stored data, timing on a chip.
- A reset in the middle of traffic. The random testbench tries that ([coverage page](fifo-coverage.md)).
- `line_not_stuck` starts counting again while the write pointer is still on the wire.

## Interview questions

**1. What is the difference between a bounded check and induction?**
A bounded check asks: can a rule break in the first N steps after the start? It says nothing about step N + 1. Induction has two parts. The base case is a bounded check of the first steps. The step asks: if the rules held for k steps in a row, from any state, can the next step break one? If both answers are no, the rules hold for ever.

**2. Why does induction need helper facts?**
The step starts from any state, also from states the design can never reach. In such a state the monitor could be at bit 3 and the transmitter at bit 7, and the next step breaks a rule. That is a false alarm. A helper fact such as "both are at the same bit" removes those states. It has to be proved together with the rest.

**3. The FIFO was proved already. Why prove the top module?**
The parts can be right and the wires between them wrong. If `ready` ignored `full`, the FIFO would do its job and refuse the byte, but the sender would think it was taken. No FIFO property breaks. Only a rule from the input port to the pin sees it. That is the first planted bug.
