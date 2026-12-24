# RV32I core: every check has one target. See README.md for what each one proves.
#   make setup      fetch the RISC-V compiler, riscv-tests and Spike into deps/
#   make all        everything below, in order
PY := python3 tools
N ?= 200

.PHONY: all setup tests random mutants programs synth plot formal formal-bugs clean
all: tests random programs mutants synth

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
formal-bugs:
	$(PY)/formal.py bugs
clean:
	rm -rf build
