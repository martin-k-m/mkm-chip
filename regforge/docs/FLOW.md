# The flow and the filelists, explained

Built with Claude Code. Everything here is lint, simulation and generic
synthesis. No FPGA, no silicon, no timing.

## Run it

From the top of the repository:

```sh
make -C regforge                              # maps/timer.toml, simple bus
make -C regforge MAP=maps/gpio.toml BUS=apb   # another map, APB bus
make -C regforge filelists TOP=soc            # build/filelists/soc.f
make -C regforge test                         # the tests of all of this
```

CI runs this on Ubuntu 24.04 (Yosys 0.33) and on a Mac with the newest Homebrew
tools (Yosys 0.71, Icarus Verilog 13, Verilator 5.054 on 26 December 2026). Cell
counts differ between them.

`MAP` is relative to `regforge/`. The output goes to `regforge/build/<map>`, or
`<map>_apb` for APB. `OUT=folder` changes that.

## The flow

One register map goes through four steps. The first failure stops everything:

```
flow: STOPPED at step 3 (simulate). Later steps did not run.
```

| Step | What runs | What it catches |
|---|---|---|
| 1 generate | `python3 -m regforge` | a bad map: overlapping bits, two registers at one address, two names that would clash |
| 2 lint | `iverilog -Wall`, `verilator --lint-only -Wall`, `cc -Werror` on the C header | unknown names, wrong widths, unused signals, a macro defined twice |
| 3 simulate | `vvp` on the generated testbench | correct Verilog that does the wrong thing |
| 4 synthesise | `yosys -c scripts/synth.tcl` | latches, signals with two drivers or none, code that only a simulator accepts |

The order is cheapest first. It also makes a failure easier to read: a wrong
simulation of code that passes lint is a real behaviour bug, not a typo.

`tests/test_flow.py` plants a fault for each step in a copy of the generator and
checks that the flow stops there and names that step. The latch is the interesting one: lint
and simulation accept it, and only the synthesis check refuses it.

The latch check runs twice in `scripts/synth.tcl`. The first time is right after
`proc`, where Yosys turns `always` blocks into cells. It must look for every latch
cell: a latch with a reset is `$adlatch` in newer versions, not `$dlatch`. The second
time is on the finished gates, because some code only becomes a latch there. An
example is a "flip-flop" whose reset loads data and whose clock changes nothing.
The check names each latch cell type, set-reset latches included, because a pattern
such as `*latch*` also matched a good flip-flop in a module with "latch" in its name.
`tests/test_synth.py` has a case for each. Of the first three
cases, with the Yosys in CI (0.33) the first version of the check
failed only on that "flip-flop". The latch with a reset got past it only on Yosys
0.72, tried by hand. CI has never run the old check on a Yosys that new.

## What the testbench sees, and what it cannot

A simulation only finds what the testbench looks at, at the time it looks. The
first version never read a register while a hardware event was arriving. So a block whose
read shows the event one clock too early passed every check, on both buses. It also read the
registers one per clock, always in map order. On the simple bus, a write that landed one
clock late had arrived by the time it was read. (On APB that one was caught.) Separate
reviews planted these bugs. Of the bugs that are now in `scripts/mutants.py`, that first
version catches 36 of 74. These changes catch the rest:

1. **Look at once.** After an access, all hardware outputs are checked before another
   clock passes. The register that was just used is read first, not in map order.
2. **Change inputs in the same clock.** Read-only inputs and events change in
   the clock of a read. The read must show the new input, and must not show
   the event yet, because that is stored at the end of the clock.
3. **Leave no gap.** Writes follow each other directly, and every register is
   written as the very first access after a reset.
4. **Be quiet too.** Events and inputs also change in clocks where every bus control line is
   low. Before, an idle clock always had junk on the write line. Every writable register is
   also written right after quiet clocks.
5. **Read with strobes high and low.** They must make no difference to a read.

What it still cannot see:

- Anything that needs a long history. A block that stops after 5000 writes passes.
- Changes inside a clock. Inputs change on the falling edge and outputs are looked at
  1 ns later and after the next falling edge. Glitches, setup and hold are invisible.
- On APB, inputs change only in ACCESS or while the bus is idle, never in SETUP.
- `bus_rdata` and `prdata` during a write or on an idle bus. Nothing checks them.
- A mistake in the rules. The generator and the testbench come from the same reading of them.
- What nobody planted. 74 of 74 is about these 74 bugs.
  [Coverage](checks/coverage.md) and a [formal proof](checks/formal.md) look at it from two other sides.

**If Verilator is missing**, the flow still runs the rest and ends with exit code
0, so you can work without it. It says `SKIPPED` at the step, and the last line is
`flow: NOT COMPLETE, skipped: verilator`. With `STRICT=1` a missing Verilator stops
the flow as a failure. CI sets that. Any other missing tool always stops it.

### Why Tcl

Commercial synthesis, timing and layout tools are driven by Tcl scripts, and
Yosys has a Tcl interpreter inside. `scripts/flow.tcl` runs in it
(`yosys -c scripts/flow.tcl`). The parts worth knowing:

- `exec` runs a program and raises an error if it fails.
- `catch` turns that error into a value, so `step` can print the step name.
- `step name {body}` is an ordinary procedure. Tcl passes the body as text, and
  `uplevel #0` runs it at the top level. That is why it looks built in.

`flow.tcl` uses no Yosys command, so `tclsh scripts/flow.tcl` works too, and CI
runs that. The Yosys commands are in `scripts/synth.tcl`, which runs in a second
Yosys. An error inside Yosys ends the whole process, so the script that reports
errors must not live in the same one.

## Filelists

A **filelist** (`.f` file) is a text file with one source file per line. Lint,
simulation and synthesis all read the same list, so they all see the same design.
Written by hand, lists go stale: somebody adds a file and one of three lists misses it.

`filelists.toml` says it once. Each **unit** has its own files and the units it
uses directly:

```toml
[unit.uart_tx_fifo]
files = ["rtl/uart_tx_fifo.v"]
needs = ["async_fifo", "uart_tx"]
```

`regforge/filelist.py` follows `needs` and writes the list for a top: what a
unit needs comes before the unit, and every file is there once. The paths are
relative to the repository root, so run the tools there:

```sh
make -C regforge filelists TOP=uart_tx_fifo
iverilog -g2012 -s uart_tx_fifo -o /tmp/fifo.vvp -f regforge/build/filelists/uart_tx_fifo.f
```

It stops with a clear message, and writes nothing, for a missing file, an
unknown unit, an empty manifest or a cycle (`dependency cycle: a -> b -> a`). If a
unit is renamed or removed, its old list is deleted from the output folder.

### Why order matters

Tools read files from top to bottom. A SystemVerilog package or a `` `define ``
must be read before the file that uses it. Modules are different: the tools
here find a module even if its file comes later. **The blocks in this repository
have only modules, so for them any order works.** The order is shown to matter
in a small test with a package: right way round, both tools accept it; the
other way round, both refuse it (`test_order_matters_to_the_tools`).

### How the ordering works

`order()` is a depth first walk. It visits everything a unit needs, then adds the
unit itself to the result, so a unit always lands after its needs. It keeps two lists:

- `done`: finished units. Meeting one again is normal (two blocks can share a CRC).
- `path`: units it is in the middle of. Meeting one of those means it walked in
  a circle. That is a cycle, and there is no correct order.

Mixing up the two is the classic mistake: then a shared unit looks like a cycle.

### What is tested

`tests/test_filelist.py` takes every unit in `filelists.toml` as a top, 10 in
all, from `uart_tx` to the RISC-V computer `soc` and `can_node`. Each list must
build in both Icarus Verilog and Yosys (`hierarchy -check`). Then it takes out one
file at a time, 26 times, and both tools must refuse every time. So no list
misses a file, and no list has one it does not need.

## Names that clash

The generator joins names: register `ctrl` with field `mode` becomes
`ctrl_mode_o` in Verilog and `TIMER_CTRL_MODE_SHIFT` in C. Different pairs can
join to the same name. Two such bugs were found and fixed:

- Register `x_y` with field `z`, and register `x` with field `y_z`. If one is
  `rw` and the other `ro`, the ports differ (`_o` and `_i`), so the old check
  let it pass. The C macros were the same. If both fields also had the same
  position, the compiler said nothing. The map is now refused.
- A register called `exp`. The testbench named an argument `exp_a_o`, which hid a
  port with that name, and a correct block failed its test. The arguments now
  end in `_exp`, and no port does.

Verilog keywords (`input`, `wire`) and internal names (`wmask`, `bus_wr`, `clk`)
are fine as names in a map. Every generated name gets a prefix or an ending, so they
are never used bare. A test checks that, and `scripts/fuzz.py` tries maps
with awkward names on both buses.

## Practice: write `order()` yourself

1. Open `regforge/filelist.py`. Delete the body of `order()`, below its docstring.
   Put `pass` there.
2. `make -C regforge practice`. It fails.
3. Write it. About 20 lines. Raise `FilelistError` with the texts that the tests ask for.
4. `make -C regforge practice` until it says `OK`. Only Python is needed. If it
   hangs, your loop never ends on a cycle: press Ctrl-C.
5. `make -C regforge test` for the real blocks (needs Icarus Verilog and Yosys).

To get the original back: `git checkout regforge/regforge/filelist.py`.

## Limits

- The manifest is written by hand. Nothing reads the Verilog to find what a
  module uses. A missing `needs` shows up when a tool refuses the list.
- `needs` is per unit, not per file. Inside a unit, files stay in the order written.
- Lists hold plain file names only: no include folders, `+define+` or libraries.
- Paths with spaces are not supported in a `.f` file.
- `soc_can` is not in the manifest. It needs files from another repository.
- The other Makefiles in this repository still name their files themselves.
  They do not use these lists.
- For `soc`, the test loads a program of zeros, because building the real one
  needs a RISC-V compiler. It checks that the design builds, not what it does.
- The flow handles one map at a time and always starts from step 1.
- Synthesis is generic gates. No clock constraint, no timing, no layout.
