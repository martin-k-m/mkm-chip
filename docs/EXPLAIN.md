# regforge, explained

This project was built with Claude Code. Do not present it as your own work
until you can explain the lines below and have changed some of them yourself.
It has run in simulation and generic synthesis only. No FPGA, no silicon.

## How it works, in plain words

A chip block often has a few **registers** that software reads and writes to
control it. Each register sits at an address and is split into **fields**.
The same facts are needed in the hardware, in the C code and in the tests. If
people type them three times, the three copies drift apart.

So you type them once, in a TOML file. Then:

1. `regforge/regmap.py` reads the file and rejects mistakes (overlapping bits,
   two registers at one address, a misspelled key).
2. `regforge/rtl.py` writes the SystemVerilog: address decode, flip-flops,
   read multiplexer.
3. `regforge/header.py` writes the C `#define` lines.
4. `regforge/tb.py` writes a testbench. A small Python model works out what
   every read should return, and the testbench compares the hardware to that.
5. `regforge/__main__.py` writes the files and the two filelists (the list of
   source files a tool should compile).
6. `scripts/run.sh` lints, compiles the header, synthesises and simulates.
   `scripts/synth.tcl` is the Yosys part, in Tcl.
7. `regforge/apb.py`, only with `--bus apb`, writes an APB bridge and an APB
   testbench. See "If asked about APB" below.

Three kinds of field:

- `rw`: software writes it, hardware uses it. Example: an enable bit.
- `ro`: hardware drives it, software reads it. Example: a counter value.
- `w1c`: hardware sets it, software writes 1 to clear it. Example: "done".

## Eight likely questions

**1. Why generate registers instead of writing them by hand?**
One file is the only source for the RTL, header, filelists and testbench, so
they cannot disagree about an address. See `regforge/__main__.py:12`.

**2. How does a byte write work?**
`bus_wstrb` has one bit per byte. It is stretched into a 32 bit mask, and each
field takes new data where the mask is 1 and keeps its old value where it is 0.
See `regforge/rtl.py:29` and `regforge/rtl.py:51`.

**3. What is write-1-to-clear, and what if hardware sets the bit while software clears it?**
Writing 1 clears that bit and writing 0 leaves it alone, so software can clear
one flag without a read-modify-write that might lose another. If both happen in
one cycle, set wins because it is ORed in last, so the event is not lost.
See `regforge/rtl.py:39` and `regforge/rtl.py:57`.

**4. What is the difference between `always_ff` and `always_comb`, and how do you avoid latches?**
`always_ff` makes flip-flops and uses `<=`, so all of them update together at
the clock edge. `always_comb` is plain logic and uses `=`. A latch appears if
some path leaves a signal unassigned, so `bus_rdata` is set to 0 first.
See `regforge/rtl.py:66`. Synthesis fails if a latch appears:
`scripts/synth.tcl:11`.

**5. What kind of reset is this?**
Active low and asynchronous: flops clear as soon as `rst_n` falls, with no
clock needed (`regforge/rtl.py:60`). The risk is at release: if `rst_n` rises
close to a clock edge, flops can go metastable. A real chip adds a reset
synchroniser. This block does not have one. The test for the async part is at
`regforge/tb.py:138`.

**6. How does the testbench know the right answer?**
A Python model of the register rules runs alongside the test generator, and its
answers are written into the testbench (`regforge/tb.py:7`). The compare uses
`!==`, so an unknown value (X) counts as wrong (`regforge/tb.py:160`).

**7. How do you know the testbench would catch a bug?**
`scripts/mutants.py` plants bugs one at a time, 10 on the simple bus and 14 on
APB, and requires each run to fail (`scripts/mutants.py:67`). It first requires the clean design to pass, and
the broken one must still compile. One trick that matters: during a read the
testbench puts junk on the write data lines, so a design that writes on reads
gets caught (`regforge/tb.py:227`).

**8. Does it synthesise? How big is it?**
Yosys turns the timer block into 202 generic cells, 46 of them flip-flops
(`scripts/synth.tcl:12`). You can check the 46 by hand: 12 bits in `ctrl`, 32
in `load`, 2 in `status`. `count` is read only, so it has none. The cell count
is Yosys generic gates, not area on a real chip.

## Weak points

- One author wrote the RTL generator, the model and the testbench from the same
  rules. If a rule is wrong, all three agree and the test passes.
- The planted bugs were chosen by that same author. Catching them does not
  prove the testbench catches every bug.
- The default bus is homemade. APB is an option (below), with no wait states.
  There is no AXI-Lite.
- Reads are combinational. On a large map that long path would limit clock speed.
- No clock domain crossing handling. All hardware inputs are assumed to be on
  `clk`. No reset synchroniser.
- Testing is directed steps plus 200 random cycles with a fixed seed. No
  coverage measurement, no assertions (SVA), no UVM.
- The testbench spells out every expected value (about 840 lines for the
  timer). It would not scale to hundreds of registers.
- 32 bit data only. No register arrays, write-only fields or clear-on-read.
- The C header is only checked to compile, plus three values in the Python
  tests. No C code is run against the hardware.
- Writing a read-only field is silently ignored.

## If asked about APB

### How it works, in plain words

APB is a simple Arm bus for slow things like control registers. There is one
master and several slaves. Every transfer takes at least two clocks.

1. **SETUP.** The master raises `PSEL` for one slave and puts out the address,
   the direction (`PWRITE`) and, for a write, the data and byte strobes.
   `PENABLE` is low. Nothing happens yet.
2. **ACCESS.** The master raises `PENABLE` and holds everything else still. If
   the slave says `PREADY`, the transfer ends at the next rising edge. A write
   lands there, and read data is taken there.

`PSLVERR` says the transfer failed. In regforge the bridge is one line of logic:
access is `PSEL && PENABLE`, and the register block sees only that. The block
itself is the same file as on the simple bus.

![One APB write and one read](img/apb-waveform.svg)

In the figure the testbench changes signals on falling edges, so you can see them
settle before the rising edge that samples them.

### Six likely questions

**1. What happens in SETUP and what happens in ACCESS?**
SETUP is `PSEL` without `PENABLE`, and no register may change. ACCESS is both
high, and the write lands on the edge that ends it. The design line is
`regforge/apb.py:41`. The testbench plays the two phases as separate tasks
(`regforge/apb.py:101` and `regforge/apb.py:109`).

**2. Why do you need `PENABLE` as well as `PSEL`?**
`PSEL` says "this transfer is for you" and each slave has its own. `PENABLE` says
"this is the second clock" and is shared by all slaves. So a slave must check
both. The testbench sends another slave's traffic, `PENABLE` high and `PSEL` low,
and expects nothing to change (`regforge/apb.py:138`).

**3. How do you know nothing happens in SETUP?**
The testbench copies every register output before SETUP and compares after the
rising edge (`regforge/apb.py:73`), and checks `PSLVERR` is low there
(`regforge/apb.py:104`). These two checks matter. A bridge that ignores `PENABLE`
writes the same data twice, so every final value is still right. With the two
checks removed, that bug passed all the other checks when this was built.

**4. What are `PREADY` and wait states?**
A slow slave holds `PREADY` low to stretch ACCESS. These registers answer in one
clock, so `PREADY` is tied high (`regforge/apb.py:44`). The specification allows
that for a slave with a fixed two clock access.

**5. When do you raise `PSLVERR`?**
In ACCESS, for an address with no register, including unaligned ones
(`regforge/apb.py:45`, `regforge/rtl.py:74`). It only counts in the last clock of
a transfer. Driving it low at other times is recommended, not required, and this
design does. A write to a read only field is not an error here.

**6. What does `PSTRB` do, and what about reads?**
One bit per byte says which bytes of `PWDATA` to write (`regforge/rtl.py:29`).
On reads a master must drive it low. A slave that forgot to check `PWRITE` would
then look correct, so test step 8 sends strobes high during reads on purpose
(`regforge/tb.py:149`). That step is what catches the "reads write" bug.

### Limits

- Tested in simulation and generic synthesis. No commercial protocol checker, no
  formal proof, no hardware. Do not say "APB compliant".
- No wait states. The testbench master does not wait either: it expects `PREADY`
  high in the first ACCESS clock.
- No `PPROT`, and none of the signals added after APB4.
- One author wrote the bridge and the testbench from the same reading of the
  specification (Arm IHI 0024). A wrong reading would pass.
- The testbench is one well behaved master with a few deliberate rule breaks.
  It does not model setup and hold times.
- One planted bug ("PSLVERR high in SETUP") breaks only a recommendation.

### Five minute try-it

On the laptop, in the same checkout as the steps further down.

1. `BUS=apb bash scripts/run.sh maps/timer.toml`. Find `PASS: 7270 checks`.
2. `cd build/timer_apb`. In `rtl/timer_apb.sv` change
   `wire access = psel && penable;` to `wire access = psel;`.
3. `iverilog -g2012 -o sim.vvp -f sim.f && vvp sim.vvp`. You should see
   `registers moved in SETUP`, and `152 of 7270 checks` failing at the end.
4. Say out loud why the written values were still right, and which check noticed.
5. `cd ../..`. The next run of step 1 puts the file back.

## Try it, about ten minutes

The simulator steps belong on the Windows laptop (WSL), which has Icarus and
Yosys. Sign in with `gh` there first if it cannot see the private repo.

1. **Get it** (1 min).
   `gh repo clone martin-k-m/regforge ~/Docs/GitHub/portfolio/regforge`, then `cd` into it.
2. **Run it** (2 min). `bash scripts/run.sh maps/timer.toml`. Find the flip-flop
   counts and the `PASS` line. Open `build/timer/rtl/timer_regs.sv`.
3. **Break the map** (1 min). In `maps/timer.toml` change one `access` to
   `acess`. Run again, read the error, then `git checkout maps/timer.toml`.
4. **Add a field** (2 min). Add
   `{ name = "irq_en", bits = "4", access = "rw" },` to `ctrl`. Run again and
   look for it in the RTL, the header (upper case there) and the testbench. Then `git checkout maps/timer.toml`.
5. **Break the hardware** (3 min). Run step 2 once more. In
   `build/timer/rtl/timer_regs.sv` change `ctrl_mode_o <= 3'h2;` to `3'h0`. Then
   `cd build/timer && iverilog -g2012 -o sim.vvp -f sim.f && vvp sim.vvp`.
   Read the `FAIL` lines and say why each one fired. `cd ../..` when done.
6. **Planted bugs** (1 min). `python3 scripts/mutants.py`. Pick one line of the
   output and explain the bug out loud.

Afterwards, the best exercise: write the timer block yourself in SystemVerilog,
put your file over `build/timer/rtl/timer_regs.sv`, and run the same compile
command until the testbench passes.
