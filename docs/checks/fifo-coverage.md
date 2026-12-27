# Check: what the FIFO testbenches really reach

Built with Claude Code. Counters: [`tb/fifo_cover.v`](../../tb/fifo_cover.v). Script: [`tools/fifo_coverage.py`](../../tools/fifo_coverage.py). New testbench: [`tb/tb_uart_tx_fifo_random.v`](../../tb/tb_uart_tx_fifo_random.v).

## What it checks

A testbench that passes says nothing about a case it never reached. `fifo_cover.v` runs next to a testbench and counts cases ("bins"): how full the FIFO was at each read and write, every pointer value, every flag change, both clocks at the same moment, resets, and the states of the transmitter. It only looks. A bin with 0 hits is a hole.

This is functional coverage, with bins chosen by hand. iverilog has no `covergroup`, so they are plain counters.

## How to run it

```sh
make fifo-coverage        # the table: 7 runs, then the holes
make fifo-random          # only the new testbench
make fifo-coverage-bugs   # shows that both can fail
```

Needs iverilog 12 or newer. `make fifo-coverage` fails if a hole appears that is not on the list in the script, or if one on the list is reached.

## What it found

The older testbenches reach every fill level, every pointer value and every flag change. Together they had these holes:

| Hole in the older testbenches | Now |
|---|---|
| a reset with words inside, or while full | closed |
| a reset in the middle of a frame (start, data, stop bit) | closed |
| the read side leaves reset first | closed |
| a write asked for during reset, and at depth 4 a read | closed |
| a write and a read at the same moment | closed |
| the sender pauses, and a frame starts after a pause | closed |
| an offer is taken back before `ready` | closed |
| the write side sees the read pointer jump by a whole DEPTH | **open** |

"Closed" means by the new testbench of the top module, which has the FIFO inside. The testbench of the FIFO alone was not changed and still has its holes. All 256 byte values are only sent at depth 16, so that bin is open for depth 4.

The open one needs a reader that stops and then empties a full FIFO within one write clock. No testbench here does that. The formal model does reach it at depth 4: that is the cover `read_jumps_by_depth` in `make formal`. So the proof of the FIFO includes this case.

## It can fail

- Two testbenches are made weaker on purpose, and the coverage shows the new holes.
  - No reset in traffic: the testbench still prints `ALL PASSED`.
  - The FIFO never fills: the older testbench has its own check for that ("the test never reached full") and fails. The script also deletes that check. Only then does it print `ALL PASSED`.
- Two planted bugs pass the older testbench of the top module and are caught by the new one: `ready` is high in reset, and a reset does not stop a frame.
- A second `assign ready = !sys_rst;` next to the right one gives X (unknown) when the FIFO is full. The first version of the new testbench took X for "not ready" and passed. A reader found that. Now it checks that `ready` is 0 or 1, and this bug is in `make fifo-coverage-bugs`.

## What it assumes and does not show

- The bins are a list made by people and tools. A case that nobody listed is not counted.
- Reached is not checked. The checks are in the testbenches.
- One seed. Another seed can miss a rare bin, so the script always uses the same one.
- The new testbench has no wire delay on the pointer bits. The older one of the FIFO has (`+SKEW`).
- No line or toggle coverage.

## Interview questions

**1. What is the difference between code coverage and functional coverage?**
Code coverage is made by the tool: was this line or branch used? Functional coverage is written by a person: did this situation happen? The older testbenches use the reset lines of the FIFO in every trial, so code coverage would count them. But no reset ever came with words inside.

**2. You have 100 % coverage and all tests pass. Are you done?**
No. Coverage says the case happened. It does not say that a check looked at the result. It also only knows the bins somebody wrote. Planted bugs test the checks: change the design and see if a test fails.

**3. You find a hole. What do you do?**
First ask if the case can happen at all. If not, take the bin out and write down why. If it can, change the random settings or write a directed test, and see the bin fill. If you leave it open, say so and say what else covers it. Here one hole stays open in simulation, and a formal cover shows that the proof includes that case.
