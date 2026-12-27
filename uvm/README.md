# uvm: a Python testbench for the APB register block

[regforge](../regforge/) generates an APB register block from a TOML map. This
folder tests that block in the **UVM style with pyuvm**: sequences, a sequencer,
a driver, a monitor, a scoreboard and functional coverage, written in Python.
It runs on [cocotb](https://www.cocotb.org/) and Icarus Verilog.
[pyuvm](https://github.com/pyuvm/pyuvm) is a Python version of the UVM classes.
This is not SystemVerilog UVM.

Everything here is simulation. Built with Claude Code. How it works:
[EXPLAIN.md](EXPLAIN.md).

```
sequences -> sequencer -> driver ==> APB pins ==> generated register block
                          hardware side ==> ro inputs, w1c set inputs  ^
                                                                       |
                  monitor (one snapshot per clock) <-------------------+
                     |--> protocol checker   (rules of the bus)
                     |--> scoreboard         (its own register model)
                     '--> coverage           (what has been exercised)
```

## Run it

Needs Icarus Verilog and Python (tested with 12.0, and 3.12 and 3.13).

```sh
cd uvm
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python3 run.py       # unchanged block, timer and gpio maps: checks and coverage
python3 bugs.py      # plant bugs one at a time and show which checks catch them
python3 closure.py   # 40 runs: coverage against number of transfers, redraws the figure
```

Each run leaves its log in `build/<name>/sim.log`. CI runs all three and fails if
`results/` differs from what is committed.

After the random transfers the test resets the block again, with a 1 ns pulse
between two clock edges, and writes a register at once. It does this once for each
register. A reset that waits for the clock fails here, and so does a register that
is not ready right after reset. These directed transfers are not counted in the
2000 and do not add coverage.

## Results

One run on 23 December 2026, and the planted bugs again on 26 December. The seeds are
fixed, so the numbers repeat.

| What | Result | Command |
|---|---|---|
| Timer block, 2000 transfers, seed 1 | 0 failed checks, 76 of 76 coverage bins, the last one at transfer 189 | `python3 run.py` |
| Gpio block, 2000 transfers, seed 1 | 0 failed checks, 65 of 65 coverage bins, the last one at transfer 335 | `python3 run.py` |
| Full closure over 20 seeds (timer) | all 20 seeds, between transfer 180 and 830, median 314.5 | `python3 closure.py` |
| Same, with plain random data and strobes | no seed closes: 66 to 70 of 76 bins after 3000 transfers | `python3 closure.py` |
| Planted bugs | 30 of 30 caught, and each of the 10 checks fires at least once | `python3 bugs.py` |

![Coverage bins hit against number of APB transfers](results/closure.svg)

The only difference between the two lines is how data, strobes and hardware
values are picked. Both use the same mix of addresses. Plain random never hits
all zeros or all ones in the 32 bit `load` and `count` fields, and often misses
them in the 8 bit `prescale` field.

## Planted bugs

Each row is one change to the generated Verilog (or, for the last three, to the
driver). The twelve from "a write lands one clock late" on are bugs in when things
happen. They are the list in `regforge/scripts/mutants.py` that tests regforge's own
testbench. "Transfer" is the first one where a check failed.

| Planted bug | Caught by | Transfer |
|---|---|---|
| wrong reset value | read-data, hw-outputs | 1 |
| write strobes ignored | read-data, hw-outputs | 8 |
| a rw field acts write-only (reads 0) | read-data | 1 |
| unused bits read back PWDATA | read-data | 1 |
| read data is X for unused bits | no-x | 1 |
| clear beats hardware set | read-data, hw-outputs | 30 |
| only 4 address bits decoded | slverr, read-data, hw-outputs | 9 |
| PREADY stuck low | setup-then-access, pready-high, access-timeout | 1 |
| PREADY adds a wait state | pready-high, hw-outputs | 1 |
| PSLVERR never set | slverr | 9 |
| PSLVERR high in SETUP | pslverr-only-in-access | 1 |
| PSLVERR on a write to a read-only register | slverr | 26 |
| acts in SETUP, not ACCESS | pslverr-only-in-access, slverr, read-data, hw-outputs | 7 |
| PSEL ignored | read-data, hw-outputs | 7 |
| reset made synchronous | hw-outputs | 2009 |
| a write lands one clock late | hw-outputs | 8 |
| a read shows a write too late | read-data | 37 |
| a write right after a write is lost | read-data, hw-outputs | 37 |
| a write after a quiet clock is lost | read-data, hw-outputs | 28 |
| asleep for two clocks after reset | read-data, hw-outputs | 2012 |
| a read needs write strobes | read-data | 2 |
| a ro input is read one clock late | read-data | 8 |
| a read shows an event before it is stored | read-data | 416 |
| an event is stored one clock late | read-data, hw-outputs | 2 |
| a w1c clear lands one clock late | read-data, hw-outputs | 20 |
| events are lost while the bus is quiet | read-data, hw-outputs | 2 |
| an output shows an event before it is stored | hw-outputs | 2 |
| master: PADDR moves in ACCESS | stable-in-access | 1 |
| master: drops PSEL after SETUP | setup-then-access | 1 |
| master: PSTRB high on reads | pstrb-zero-on-read | 1 |

## The checks

| Check | Rule |
|---|---|
| `setup-then-access` | SETUP is followed by ACCESS, and ACCESS only follows SETUP |
| `stable-in-access` | PADDR, PWRITE, PWDATA and PSTRB hold from SETUP to the end |
| `pstrb-zero-on-read` | PSTRB is 0 on reads |
| `pready-high` | PREADY is 1 in ACCESS (this block has no wait states) |
| `access-timeout` | a transfer finishes |
| `pslverr-only-in-access` | PSLVERR is 0 outside ACCESS |
| `no-x` | PRDATA, PREADY, PSLVERR and hardware outputs are never X or Z |
| `slverr` | PSLVERR is 1 exactly for an address with no register |
| `read-data` | PRDATA matches the register model |
| `hw-outputs` | the block's hardware outputs match the register model, every clock |

## Coverage bins (timer block)

| Group | Bins | What must happen |
|---|---|---|
| access | 8 | each register read and written |
| field read | 20 | each field read back as zero, all ones, and in between |
| field write | 15 | the same values written to each writable field, all its bytes enabled |
| strobe | 16 | a write with every PSTRB value |
| back to back | 7 | read and write pairs with no idle clock, and write then read of one register |
| w1c | 6 | each flag set by hardware, cleared by software, and both on one clock |
| illegal | 4 | read and write of an unaligned address and of an unused one |

## What is not covered

- The block ties PREADY high, so there are no wait states and no wait state
  bins. The driver does wait for PREADY, but only the planted bug uses that.
- regforge has no write-only field type. The nearest planted bug is a rw field
  that reads as 0.
- A block that ignores PWRITE, so that reads write too, passes this testbench. A
  master that follows the rules holds PSTRB at 0 on a read, so that write changes
  nothing. The testbench inside regforge does catch it.
- Bugs are planted in the timer block only. The gpio block is only run unchanged.
- 100 % means every bin on this list was hit. It does not mean the block has no
  bugs. No code coverage was measured.
- One simulator, no FPGA or silicon, no commercial protocol checker. This is not
  a claim of APB compliance.
