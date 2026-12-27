# regforge

A small register generator. One TOML register map goes in. Out come:

- `rtl/<name>_regs.sv`: a synthesizable SystemVerilog register block
- `include/<name>_regs.h`: offsets, reset values, shifts and masks for C
- `rtl.f` and `sim.f`: filelists for lint, synthesis and simulation
- `tb/tb_<name>_regs.sv`: a self-checking testbench

The block has a simple bus by default. `--bus apb` puts an AMBA APB slave
interface in front of it and writes an APB testbench instead.

This is a learning project, built with Claude Code. It has only been run in
lint, simulation, formal proof and generic synthesis (Icarus Verilog, Verilator, Yosys). It has
not been on an FPGA or in silicon.

## Run it

Needs Python 3.11 or newer (no packages), Icarus Verilog, Yosys and a C compiler.
Verilator is used for extra lint. If it is missing, the flow says so.

```sh
make                                  # generate, lint, simulate, synthesise maps/timer.toml
make MAP=maps/gpio.toml BUS=apb       # another map, the APB build
make filelists                        # ordered .f files for other blocks of this repository
make mutants                          # plant bugs on both buses, each must be caught
make fuzz                             # 50 random maps per bus, 25 of them with awkward names
make formal                           # prove the APB blocks of both maps
make formal-bugs                      # planted bugs, each must break a proof
make coverage                         # what the APB testbench exercises
make test                             # tests of the generator, the filelists and the flow
python3 scripts/plot_apb.py           # redraw the APB figure from a simulation
```

Just generate: `python3 -m regforge maps/timer.toml -o build/timer` (add `--bus apb` for APB)

## Results

From the CI run on 26 December 2026 (Ubuntu 24.04, Icarus Verilog, Verilator, Yosys). All of it is simulation, formal proof and generic synthesis.

| What | Simple bus | APB |
|---|---|---|
| Testbench on `maps/timer.toml` | 5131 checks pass | 9450 checks pass |
| Testbench on `maps/gpio.toml` | 4466 checks pass | 8471 checks pass |
| Planted bugs, timer (`scripts/mutants.py`) | 22 of 22 caught | 27 of 27 caught |
| Planted bugs, gpio | 12 of 12 caught | 13 of 13 caught |
| Random maps (`scripts/fuzz.py`), half with awkward names | 50 of 50 pass | 50 of 50 pass |
| Formal proof (`scripts/formal.py`), timer and gpio | through the APB block | 18 of 18 and 20 of 20 properties proved |
| Planted bugs against the proof | not run | 43 of 43 break a proof |
| Coverage bins of the testbench, timer and gpio | not measured | 667 of 667 and 550 of 550 |
| Yosys, timer block, generic cells | 202, 46 of them flip-flops | 202, 46 of them flip-flops |

Cell counts are generic gates, not area on a real chip, and they change with the
Yosys version: these are Yosys 0.33 in CI, and Yosys 0.52 gives 203 for the APB
timer. On both maps and both buses, 12 of the planted bugs are about when things
happen: a value that comes too late or too early, a write or an event that is lost
at the wrong moment, a read that depends on the write strobes. APB has a thirteenth, in the
bridge. An earlier testbench missed most of those: see [docs/FLOW.md](docs/FLOW.md).

The three newest checks have a page each, with what they do not show:
[formal proof](docs/checks/formal.md), [reachability](docs/checks/reachability.md)
and [coverage](docs/checks/coverage.md).

## The map

```toml
[block]
name = "timer"
addr_width = 8

[[register]]
name = "ctrl"
offset = 0x00
field = [{ name = "enable", bits = "0", access = "rw", reset = 0 }]
```

| access | software | hardware port |
|---|---|---|
| `rw` | reads and writes | `<reg>_<field>_o` |
| `ro` | reads only | `<reg>_<field>_i` |
| `w1c` | reads, writes 1 to clear | `<reg>_<field>_set_i` and `<reg>_<field>_o` |

## The simple bus (default)

One access per clock, no wait states.

- Write: `bus_valid=1`, `bus_write=1`. Takes effect on the rising edge.
  `bus_wstrb` picks which bytes change.
- Read: `bus_valid=1`, `bus_write=0`. `bus_rdata` is combinational.
- `bus_err=1` for an address with no register, including unaligned ones.
- Writing a `ro` field does nothing and is not an error.
- If hardware sets a `w1c` bit in the same cycle software clears it, set wins.
- Reset is `rst_n`, active low and asynchronous.

## APB option

`--bus apb` adds `rtl/<name>_apb.sv`, a small bridge around the same register
block. Signals: `psel`, `penable`, `pwrite`, `paddr`, `pwdata`, `pstrb`,
`prdata`, `pready`, `pslverr`. `clk` and `rst_n` are what APB calls PCLK and PRESETn.

- A transfer is one SETUP clock, then one ACCESS clock. Registers change only on
  the rising edge that ends ACCESS.
- `pready` is always 1, so there are no wait states.
- `pslverr` is 1 in ACCESS for an address with no register.

![One APB write and one read, drawn from the simulation](docs/img/apb-waveform.svg)

These signals and this timing are tested in simulation, and the properties in
[docs/checks/formal.md](docs/checks/formal.md) are proved. No commercial protocol
checker and no hardware was used, so this is not a claim of protocol compliance.

How it works, and its weak points: [docs/EXPLAIN.md](docs/EXPLAIN.md).
The flow, the filelists and a part to write yourself: [docs/FLOW.md](docs/FLOW.md).
