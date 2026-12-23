# regforge

A small register generator. One TOML register map goes in. Out come:

- `rtl/<name>_regs.sv`: a synthesizable SystemVerilog register block
- `include/<name>_regs.h`: offsets, reset values, shifts and masks for C
- `rtl.f` and `sim.f`: filelists for lint, synthesis and simulation
- `tb/tb_<name>_regs.sv`: a self-checking testbench

This is a learning project, built with Claude Code. It has only been run in
lint, simulation and generic synthesis (Icarus Verilog, Verilator, Yosys). It has
not been on an FPGA or in silicon.

## Run it

Needs Python 3.11 or newer (no packages), Icarus Verilog, Yosys and a C compiler.
Verilator is used for extra lint if it is installed.

```sh
bash scripts/run.sh maps/timer.toml   # generate, lint, header check, synthesis check, simulate
python3 scripts/mutants.py            # plant 10 bugs, the testbench must catch each
python3 scripts/fuzz.py               # 25 random maps through lint and simulation
python3 -m unittest discover -s tests # checks on the Python side only
```

Just generate: `python3 -m regforge maps/timer.toml -o build/timer`

## Results

From the CI run on 22 December 2026 (Ubuntu 24.04, Icarus Verilog, Verilator, Yosys). All of it is simulation and generic synthesis.

| What | Result |
|---|---|
| Testbench on `maps/timer.toml` | 3616 checks pass |
| Testbench on `maps/gpio.toml` | 3107 checks pass |
| Planted bugs (`scripts/mutants.py`) | 10 of 10 caught |
| Random maps (`scripts/fuzz.py`) | 25 of 25 pass lint and simulation |
| Yosys, timer block | 202 generic cells, 46 of them flip-flops. Not area on a real chip |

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

## The bus

One access per clock, no wait states.

- Write: `bus_valid=1`, `bus_write=1`. Takes effect on the rising edge.
  `bus_wstrb` picks which bytes change.
- Read: `bus_valid=1`, `bus_write=0`. `bus_rdata` is combinational.
- `bus_err=1` for an address with no register, including unaligned ones.
- Writing a `ro` field does nothing and is not an error.
- If hardware sets a `w1c` bit in the same cycle software clears it, set wins.
- Reset is `rst_n`, active low and asynchronous.

How it works, and its weak points: [docs/EXPLAIN.md](docs/EXPLAIN.md).
