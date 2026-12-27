# Check: the proofs are not empty

Built with Claude Code. Covers: part 4 of [`formal/uart_tx_fifo_props.vh`](../../formal/uart_tx_fifo_props.vh), and part 5 of [`formal/async_fifo_props.vh`](../../formal/async_fifo_props.vh), which was there before.

## What it checks

An `assume` that is too strong removes cases. If it removes the case "FIFO is full", the rule "no write when full" still passes, but it says nothing. A `cover` asks the solver for one example of a case under the same assumptions.

For `uart_tx_fifo`, depth 4, 2 clocks per bit:

| Cover | Case | Found at step |
|---|---|---|
| `byte_refused` | a byte is offered and `ready` is low, because the FIFO is full | 13 |
| `design_holds_max` | DEPTH + 1 bytes inside | 21 |
| `followed_byte_sent` | the byte that the solver follows has been sent | 53 |
| `next_frame_follows` | two frames with one idle clock between them | 57 |
| `pointers_wrap` | 8 bytes sent, all empty again: both pointers went through all their values | 347 |

The FIFO alone had five covers before this page (`make formal`): full, empty after full, both pointers wrap, a followed word comes out, a bit arrives late. One is new: `read_jumps_by_depth`, the reader empties a full FIFO between two write clock edges. No testbench reaches that ([coverage page](fifo-coverage.md)).

The step numbers are from yosys 0.52. With Ubuntu 24.04's yosys 0.33, which CI uses, each one is one higher.

## How to run it

```sh
make formal-top-covers   # some seconds
```

## What it assumes

The assumptions of the proof, and more: a fixed clock pattern, a sender that offers eight bytes at once, no late bits. Extra assumptions are safe for a cover. They only remove traces, so a trace that is found is also allowed in the proof. For an `assert` the same trick would be wrong.

## It can fail

The script has a self-test. It adds one assumption that is too strong on purpose: the sender stops after two bytes.

- **The induction still passes** with it. So the proof alone does not notice the mistake.
- The covers run twice for 30 steps, with a sender that is free to offer a byte or not. The only difference is that assumption. Without it `byte_refused` and `design_holds_max` are reached. With it neither is.

The self-test looks at these two covers only. The other three need more than 30 steps.

## What it does not show

- One example exists. Not that the case is common, or that every way to reach it was looked at.
- The step numbers belong to this clock pattern. They are not the shortest traces of the real assumptions.
- Covers were run for depth 4 only.

## Interview questions

**1. What is a vacuous proof?**
A proof that passes because the interesting case never happens. "If full, then no write" is true when full is impossible. The usual cause is an `assume` that is too strong, or two that contradict each other.

**2. How do you find one?**
Write a cover for the left side of each rule, and for the end of a long story: fill it, empty it, wrap the pointers. Run it with the assumptions of the proof. If a cover is not reached, look at the assumptions first. A planted bug that is not caught is the other sign.

**3. Why may you add assumptions for a cover but not for an assert?**
A cover asks "is there one trace?". A trace found in a smaller set is also in the bigger set. An assert asks "is there no bad trace?". In a smaller set you can miss the bad one.
