# How the testbench works

## The thing under test

The block has a few registers behind an APB port. One APB transfer takes two
clocks. SETUP has PSEL high and PENABLE low. ACCESS has both high. A write
happens on the clock edge that ends ACCESS.

Fields come in three kinds. `rw` is read and written by software. `ro` is driven
by the rest of the chip and only read. `w1c` is a flag: the chip sets it and
software clears it by writing a 1.

## Why split it into parts

UVM splits a testbench so that making traffic, moving pins, watching pins and
judging results are separate jobs. Each part can be replaced without touching the
others.

| Part | Job | File |
|---|---|---|
| sequence item | one transfer: read or write, address, data, strobes, idle gap | `apb.py` |
| sequence | decides which transfers to send | `apb.py` |
| sequencer | hands items from the sequence to the driver | pyuvm |
| driver | turns an item into SETUP and ACCESS on the pins | `apb.py` |
| monitor | records every pin once per clock, drives nothing | `apb.py` |
| hardware side | plays the chip: changes `ro` inputs, pulses `set` inputs | `env.py` |
| protocol checker | checks bus rules, knows nothing about registers | `checks.py` |
| scoreboard | checks values against its own model | `checks.py` |
| coverage | counts what the traffic actually did | `fcov.py` |
| env and test | builds and connects the parts, runs the sequences | `env.py` |

## Timing

The clock is 10 ns. Inputs change on the falling edge. The monitor samples 4 ns
later, 1 ns before the rising edge. So it sees the values the flip-flops are
about to capture, and there is no race between driving and sampling.

## The second reset

Random traffic cannot find a problem with reset, because reset happens before it
starts. So at the end `env.py` writes all ones to every register, pulses `rst_n`
low between two clock edges and writes a register right away, once for each
register. An asynchronous reset clears the block without a clock. A synchronous one
misses the pulse.

## The scoreboard and its model

`regmodel.py` reads the same TOML map as the generator, with its own code. For
each clock the scoreboard does four things, in this order:

1. Compare the hardware outputs with what the model has stored.
2. Take the current `ro` inputs into the model, because reads see them at once.
3. If a transfer finishes on this clock, check PSLVERR and, for a read, PRDATA.
4. Act out the clock edge: apply the write, then apply the hardware `set` bits.

Doing the set after the write means that when hardware sets a flag on the same
clock that software clears it, the flag stays set.

## Constrained random

Plain random 32 bit data is almost never zero or all ones, and those are the
values that break hardware. So the sequence picks each field on its own: a quarter
zero, a quarter all ones, half anything. Half of all writes enable all four
bytes. One time in four it repeats the last address, so a register is written and
then read. About 15 % of fresh addresses have no register.

Every random choice comes from the seed, so a failing run can be repeated.

## Coverage and closure

Passing checks say nothing about what was never tried. The coverage list says what
must be tried, and it is built from the map before the run starts. "Closure" is
reaching every bin. `closure.py` records, for each bin, the transfer that first
hit it, so one run gives the whole curve.

## Showing the checks can fail

`bugs.py` changes one line of the generated Verilog at a time and runs the same
test. A bug is caught if any check fails. The script also fails if some check
never fired in any run, because that check has not been shown to work.

Three rules are about the master, and no bug in the block can break them. For
those, `faults.py` has broken drivers. The test swaps one in with the UVM factory:
the environment asks the factory for an `ApbDriver` and gets the broken subclass.

## Limits

See "What is not covered" in the [README](README.md).
