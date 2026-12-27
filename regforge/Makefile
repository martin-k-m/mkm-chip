# regforge: one command from register map to checked hardware. See docs/FLOW.md.
#   make                               the flow for maps/timer.toml on the simple bus
#   make MAP=maps/gpio.toml BUS=apb    another map, the APB bus. STRICT=1: no tool may be missing
#   make filelists                     ordered .f files for the blocks named in filelists.toml
#   make filelists TOP=soc             only one of them
#   make test                          all tests. Needs iverilog, yosys and a C compiler
#   make practice                      only the tests of order() in regforge/filelist.py
#   make mutants / make fuzz           planted bugs / random maps
#   make formal / make formal-bugs     prove the APB blocks / planted bugs must break a proof
#   make coverage                      what the APB testbench exercises. An empty bin is a failure
MAP ?= maps/timer.toml
BUS ?= simple
OUT ?=
STRICT ?=
VERILATOR ?= verilator
TOP ?=
PY := python3

.PHONY: flow filelists test practice mutants fuzz formal formal-bugs coverage clean
flow:
	@MAP="$(MAP)" BUS="$(BUS)" OUT="$(OUT)" STRICT="$(STRICT)" VERILATOR="$(VERILATOR)" \
	  yosys -Q -T -c scripts/flow.tcl

filelists:
	@$(PY) -m regforge.filelist filelists.toml $(TOP) -o build/filelists

test:
	$(PY) -m unittest discover -s tests

practice:
	$(PY) -m unittest tests.test_filelist.Order

mutants:
	$(PY) scripts/mutants.py

fuzz:
	$(PY) scripts/fuzz.py

formal:
	$(PY) scripts/formal.py

formal-bugs:
	$(PY) scripts/formal.py --bugs

coverage:
	$(PY) scripts/coverage.py
	$(PY) scripts/coverage.py --selftest

clean:
	rm -rf build
