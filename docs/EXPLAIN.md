# regforge, explained

This project was built with Claude Code. It has run in simulation and generic synthesis only. No FPGA, no silicon.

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
   testbench. See "APB" below.

Three kinds of field:

- `rw`: software writes it, hardware uses it. Example: an enable bit.
- `ro`: hardware drives it, software reads it. Example: a counter value.
- `w1c`: hardware sets it, software writes 1 to clear it. Example: "done".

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

## APB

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

### Limits

- Tested in simulation and generic synthesis. No commercial protocol checker, no
  formal proof, no hardware. It is not claimed to be APB compliant.
- No wait states. The testbench master does not wait either: it expects `PREADY`
  high in the first ACCESS clock.
- No `PPROT`, and none of the signals added after APB4.
- One author wrote the bridge and the testbench from the same reading of the
  specification (Arm IHI 0024). A wrong reading would pass.
- The testbench is one well behaved master with a few deliberate rule breaks.
  It does not model setup and hold times.
- One planted bug ("PSLVERR high in SETUP") breaks only a recommendation.

### Try APB

On the laptop, in the same checkout as the steps further down.

1. `BUS=apb bash scripts/run.sh maps/timer.toml`. Find `PASS: 7270 checks`.
2. `cd build/timer_apb`. In `rtl/timer_apb.sv` change
   `wire access = psel && penable;` to `wire access = psel;`.
3. `iverilog -g2012 -o sim.vvp -f sim.f && vvp sim.vvp`. You should see
   `registers moved in SETUP`, and `152 of 7270 checks` failing at the end.
4. Why were the written values still right, and which check noticed?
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
   Read the `FAIL` lines and see why each one fired. `cd ../..` when done.
6. **Planted bugs** (1 min). `python3 scripts/mutants.py`. Pick one line of the
   output and explain the bug out loud.

Afterwards, the best exercise: write the timer block yourself in SystemVerilog,
put your file over `build/timer/rtl/timer_regs.sv`, and run the same compile
command until the testbench passes.
