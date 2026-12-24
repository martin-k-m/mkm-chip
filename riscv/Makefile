# RV32I core: every check has one target. See README.md for what each one proves.
#   make setup      fetch the RISC-V compiler, riscv-tests and Spike into deps/
#   make all        everything below, in order
#   make soc        the small computer of fpga/soc.v in simulation (SOC.md)
#   make soc-gates  the same test on the iCE40 netlist
#   make timing     place and route for the UP5K, clock speed over several seeds
# The last two need: pip install -r fpga/requirements.txt
PY := python3 tools
N ?= 200
SEEDS ?= 10

.PHONY: all setup tests random mutants programs synth plot formal formal-ram formal-bugs soc soc-gates timing bitstream flash clean
all: tests random programs mutants synth soc

setup:
	bash tools/setup.sh
tests:
	$(PY)/run_riscv_tests.py
random:
	$(PY)/random_compare.py $(N)
programs:
	$(PY)/programs.py
mutants:
	$(PY)/mutants.py
synth:
	$(PY)/synth.py
plot:
	$(PY)/plot.py
formal:
	$(PY)/formal.py design
formal-ram:
	$(PY)/formal.py ram
formal-bugs:
	$(PY)/formal.py bugs
soc:
	$(PY)/soc.py sim
	$(PY)/soc.py bugs
soc-gates:
	$(PY)/soc.py gates
timing:
	$(PY)/soc.py timing $(SEEDS)
# A board (BRINGUP.md). Seed 1 is one of the seeds that make 12 MHz.
BIN ?= build/soc/soc.bin
bitstream:
	$(PY)/soc.py timing 1
	yowasp-icepack build/soc/pnr-111-1.asc build/soc/soc.bin
flash:
	openFPGALoader -b ice40_generic $(BIN)
clean:
	rm -rf build
