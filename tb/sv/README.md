# SystemVerilog assertions on the async FIFO

A small testbench for [`rtl/async_fifo.v`](../../rtl/async_fifo.v) in SystemVerilog, run with Verilator. Built with Claude Code. Simulation only.

```sh
make sva            # the FIFO as it is, depth 4 and 16
make sva-bugs       # 14 planted bugs: which assertion notices each one
make sva-practice   # checks the three assertions in practice/my_props.sv
make sva-probes     # what the installed tools do with each construct (some minutes)
```

Needs `make`, `python3`, `verilator` 5.020 or newer and a C++ compiler. CI runs all of it with Verilator 5.020 (Ubuntu 24.04) and 5.055 (a development build).

## The parts

| File | What |
|---|---|
| `tb_fifo_sva.sv` | two clocks, a driver for each, a scoreboard with a queue, 20 trials with different clock periods |
| `fifo_sva.sv` | 14 concurrent assertions and 7 covers, and the `bind` that puts them inside the FIFO |
| `sva_log.sv` | counts failures and cover hits by name |
| `check.py` | builds and runs, plants the bugs, checks the practice part |
| `practice/my_props.sv` | three more assertions, to delete and write yourself |
| `probes/` | one tiny file per language feature, and the script that prints the table below |

**What is new here.** `tb/tb_async_fifo.v` checks from outside, with Verilog-2005 code and random wire delay. `formal/async_fifo_props.vh` asks a solver about all cases. This one writes the rules as `assert property`, the form that verification teams use. It adds rules about time ("on the next edge", "within three edges") and says by name which rule broke. It has no wire delay, and it tries far fewer cases than the solver.

**How a value is read.** An assertion sees each signal as it was just before the clock edge. A pointer that changes on edge 5 is seen with its new value on edge 6. So "an accepted write moves the pointer by one" needs `|=>` (next edge), not `|->` (same edge).

**Two clocks.** Each assertion has one clock. The words inside are counted by the checker from the ports alone: writes on `wclk`, reads on `rclk`. If it used the design's pointers, a pointer bug would change both in the same way and stay hidden.

## Planted bugs

`make sva-bugs` changes a copy of the FIFO, one bug at a time. The names are the assertions that must notice it. Often others fail too, and the script prints them.

| Bug | Noticed by |
|---|---|
| full is not cleared by reset | `w_reset` |
| empty is low after reset | `r_reset` |
| write pointer ignores full | `w_hold` |
| read pointer ignores empty | `r_hold` |
| write pointer steps by two | `w_step` |
| read pointer steps by two | `r_step` |
| binary pointers cross instead of Gray code | `w_one_bit`, `r_one_bit` |
| full one write late | `w_no_overflow` |
| empty one read late | `r_no_underflow` |
| full stays while writes are asked | `w_full_drops` |
| empty stays while reads are asked | `r_empty_drops` |
| memory is written when full | only the scoreboard (`data_order`) |
| one flip-flop synchronizer | only `w_two_flops`, `r_two_flops` |
| Gray code made after the flip-flop | **nothing** |

Each of the 14 assertions fails for at least one bug, so none of them is always true.

**The last two rows matter most.** On a chip, a flip-flop that samples a changing signal can hang between 0 and 1 for a while. A simulator always gives a clean 0 or 1. So with one flip-flop in the synchronizer no rule about data, order or flags fails: the data is right. `w_two_flops` and `r_two_flops` do notice, but only because they count edges: a flag that falls one edge early means that a flip-flop is missing. They do not show that two are enough. In the last bug the XOR gates of the Gray code sit after the flip-flop, so on a chip the crossing wires can glitch. In this simulation every value is the same on every edge, and no assertion on these signals can tell. Finding that takes a clock domain crossing lint tool or a review.

## What the free tools support

Measured by `probes/run_probes.py`, not taken from a manual. Every probe has an assertion that **must fail**. If a tool accepts the file and nothing fires, the tool skipped it.

| Construct | iverilog 12 | iverilog 12 `-gsupported-assertions` | yosys 0.33 | Verilator 5.020 | Verilator 5.020, no flags | Verilator 5.055 | Verilator 5.055, no flags |
|---|---|---|---|---|---|---|---|
| `assert (...)` in a clocked block | works | works | works | works | IGNORED | works | works |
| `$past` in such an assert | error at run time | error at run time | works | works | IGNORED | works | works |
| `assert property (@(posedge clk) ...)` | error | IGNORED | error | works | IGNORED | works | works |
| `\|->` | error | error | error | works | IGNORED | works | works |
| `\|=>` | error | error | error | works | IGNORED | works | works |
| `##1` | error | error | error | error | error | works | works |
| `##[1:3]` | error | error | error | error | error | works | works |
| `$past` | error | error | error | works | IGNORED | works | works |
| `$stable` | error | error | error | works | IGNORED | works | works |
| `$rose` | error | error | error | works | IGNORED | works | works |
| `disable iff` | error | IGNORED | error | works | IGNORED | works | works |
| `disable iff` with `\|=>`, attempt began in reset | error | error | error | works | IGNORED | works | works |
| named `property` | error | error | error | works | IGNORED | works | works |
| named `sequence` | error | error | error | error | error | works | works |
| `throughout` | error | error | error | error | error | works | works |
| `s_eventually` | error | error | error | error | error | works | works |
| `cover property` | error | IGNORED | error | works | IGNORED | works | IGNORED |
| `bind` | error | error | IGNORED | works | IGNORED | works | works |
| assertions on two unrelated clocks | error | IGNORED | error | works | IGNORED | works | works |
| `clocking` block | error | error | error | works | works | works | works |
| queue | works | works | error | works | works | works | works |
| `covergroup` | error | error | error | error | error | works | works |
| `randomize()` with a `constraint` | error | error | error | ignored (CONSTRAINTIGN) | ignored (CONSTRAINTIGN) | works | works |

- **works**: the assertion that must fail did, and the one that must hold stayed quiet. For the last rows: the construct gave the right result.
- **IGNORED**: accepted, never checked, no message. The dangerous one: a green run that tested nothing.
- **ignored (NAME)**: the tool stops with warning NAME. If you wave the warning through, the construct has no effect.
- **WRONG**: it ran and gave a wrong result. **error**: it does not compile or does not start.

"Verilator" means with `--assert --coverage-user`, "no flags" means without those two. CI measures the table again and fails if a cell is different.

What it means:

1. **Verilator 5.020 without `--assert` skips every assertion and says nothing.** The newer one checks them by default. (`bind` is IGNORED there because of the assertion inside, not because of `bind`.)
2. **`cover property` does nothing without `--coverage-user`,** in both versions.
3. **iverilog's own error message suggests `-gsupported-assertions`.** With it the simple `assert property` compiles and is never checked.
4. **yosys** takes plain `assert (...)` in a clocked block, `$past` included. That is why `formal/` is written that way. Its open front end stops at the `@` in `assert property (@(posedge clk) ...)`. Version 0.33 reads `bind` and drops it.
5. **Verilator 5.020 has no `##1`, no sequences and no `s_eventually`.** The assertions here must run on it, so they look back with `$past(x, 3)` instead of forward with `##[1:3]`.
6. **`clocking` blocks were not safe to use here.** The first version of this testbench drove the FIFO through two clocking blocks, one for each clock. It passed on 5.055. On 5.020 it said that the good FIFO was broken, from the first write on. With drivers on the falling edge both versions pass. The small probe with one clock works on 5.020, so the exact cause was not found. A "works" in the table is not a promise for bigger code.
7. **No functional coverage and no constrained random in this testbench.** 5.020 has no `covergroup` and ignores a `constraint`. In 5.055 both small probes work (the solver `z3` was installed there). The random numbers here are plain `$urandom_range`, and the coverage is 7 `cover property` lines.

iverilog 14 and yosys 0.72 gave the same results on 26 Dec 2026, except that yosys 0.72 rejects this `bind` with an error. One small probe per construct shows that this form works, not that every form does. Commercial simulators were not used.

## Practice

Open `practice/my_props.sv`, delete the lines between `>>> your code` and `<<< your code`, and write the three assertions from the text at the top. Then `make sva-practice`. Each one must stay quiet on the good FIFO and catch its own planted bug, so an assertion that is always true does not pass. `make sva-practice-selftest` shows that the check rejects seven wrong versions.

## Limits

- 20 trials with one random seed at each depth. Not a proof: see `make formal` for that.
- Zero wire delay. No metastability.
- Verilator has only 0 and 1, no X. A register that is never reset is noticed only because some trials reset a FIFO that still has words in it.
- Requests are off during reset, and both resets are always held together.
- `w_two_flops` and `r_two_flops` describe this design. A FIFO with three flip-flops would need other numbers.
- The practice check runs each assertion against one planted bug. It can accept a rule that is too weak in some other way.
