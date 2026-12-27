# regforge, explained

This project was built with Claude Code. It has run in simulation, formal proof and generic synthesis only. No FPGA, no silicon.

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
6. `make` runs `scripts/flow.tcl`: generate, lint, simulate, synthesise.
   `scripts/synth.tcl` is the Yosys part. See [FLOW.md](FLOW.md).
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
  prove the testbench catches every bug. A separate review showed that: it
  found timing bugs that all passed. They are caught now, see [FLOW.md](FLOW.md).
- The default bus is homemade. APB is an option (below), with no wait states.
  There is no AXI-Lite.
- Reads are combinational. On a large map that long path would limit clock speed.
- No clock domain crossing handling. All hardware inputs are assumed to be on
  `clk`. No reset synchroniser.
- Testing is directed steps plus 200 random accesses with a fixed seed. Coverage is
  [measured](checks/coverage.md) on the APB testbench only. No assertions (SVA) and no UVM in this folder.
- The testbench spells out every expected value (about 1240 lines for the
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

- Tested in simulation and generic synthesis, and [proved](checks/formal.md) against properties
  from the register map. No commercial protocol checker, no hardware. It is not claimed to be APB compliant.
- No wait states. The testbench master does not wait either: it expects `PREADY`
  high in the first ACCESS clock.
- No `PPROT`, and none of the signals added after APB4.
- One author wrote the bridge and the testbench from the same reading of the
  specification (Arm IHI 0024). A wrong reading would pass.
- The testbench is one well behaved master with a few deliberate rule breaks.
  It does not model setup and hold times.
- One planted bug ("PSLVERR high in SETUP") breaks only a recommendation.
