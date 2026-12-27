# Check 3: coverage of the generated testbench

Built with Claude Code. Code: `scripts/coverage.py`.

## What it checks

The testbench says `PASS: 9450 checks`. That does not say what it tried. This check lists
what it should try, from the register map, before the simulation runs. Each item is a **bin**. Then it
watches the simulation and reports the empty ones.

| Group | Bins |
|---|---|
| register | each register read and written |
| strobes | each register written with all 16 values of `PSTRB` |
| read value | each field bit read as 0 and as 1 |
| rw bit | each bit written 1 over 0, 0 over 1, and a different value with the strobe off |
| ro bit | a write of the opposite value to each read only bit |
| w1c bit | set, cleared, kept on write 0, kept with strobe off, event with a clear, event in a read |
| reset | each stored bit changed by a reset |
| order | each pair of transfers with no gap: read or write, register to register |
| select | idle clocks, and transfers to another slave, also at our addresses |
| error | read and write at 1, 2 and 3 bytes past each register, and at every unused word (up to 64 words) |

## Run it

```sh
make coverage                                # fails if a bin is empty or the testbench fails. Needs only Icarus Verilog
python3 scripts/coverage.py --selftest       # the check must be able to fail
python3 scripts/coverage.py --fuzz 25        # 25 random maps and 25 with awkward names too
```

A second top module prints the pins at each rising clock edge. Python reads the lines and ticks the bins.

## What it found

| Map | Before | Now |
|---|---|---|
| timer | 554 of 667 | 667 of 667 |
| gpio | 508 of 550 | 550 of 550 |

Before, some strobe values, some orders and most unused addresses were never tried. One bug
shows why it matters: if the unused address `0x9c` also writes `ctrl`, the old testbench
passes. Step 10 of the testbench now fills these holes.

The random maps showed one more. A `w1c` field that **resets to 1** was never 0 when a reset came,
so a block whose reset works only once passed. The testbench now clears such a bit first.
`tests/test_checks.py` keeps that bug.

## What a planted bug does

`--selftest` connects an event input to 0, and sticks a data bit at 0. The bins that need them become
empty. It also cuts steps 8 and 10 out of the testbench, and their bins become empty.

## What it assumes

- The list of bins is the right list. It is a choice, made by the author of the testbench.
- The pins at the rising edge tell the whole story of that clock.

## What it does not show

- **That anything was checked.** A bin counts what happened, not whether the testbench would notice a
  mistake. Planted bugs (`make mutants`) test that. A block with a bug can fill every bin, so
  the command also fails when the testbench does not end with `PASS`.
- Combinations that nobody listed: pairs of bits, long sequences, special data values.
- Unaligned addresses away from a register, such as `0x9d`. No bin asks for them. In the
  timer, a bug there passes the testbench and only the [proof](formal.md) sees it.
- Unused words in an address space of more than 64 words. There one is enough for the bin.
- Resets at every moment, or inputs that change in SETUP.
- The simple bus testbench. Only the APB one is measured. They share the same steps.
- Line or branch coverage of the Verilog. This is functional coverage only.

## Interview questions

**Coverage is 100 %. Are you done?**
No. Every listed bin was hit. A missing bin does not show up, and coverage does not
say that the result was checked. Planted bugs and formal answer other questions.

**What is the difference between functional and code coverage?**
Code coverage asks which lines ran, and a tool measures it. Functional coverage asks which
situations from the specification happened, and a person writes the list. A feature that is missing from
the RTL has no lines to miss, but its functional bins stay empty.

**A bin stays empty after many random tests. What do you do?**
First ask if it is possible at all. If not, remove it and write down why. If it is, write a directed
test or change the random weights. That is what step 10 does for the orders and the strobes.
