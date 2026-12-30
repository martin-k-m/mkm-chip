# RV32I core: every check has one target. See README.md for what each one checks.
#   make demo       the small computer end to end, with numbers. Needs iverilog;
#                   yosys and nextpnr-ice40 add the netlist and the estimates
#   make setup      fetch the RISC-V compiler, riscv-tests and Spike into deps/
#   make all        everything below, in order
#   make soc        the small computer of fpga/soc.v in simulation (SOC.md)
#   make soc-gates  the same test on the iCE40 netlist
#   make timing     place and route for the UP5K: size and clock speed of the small
#                   computer and of the core alone, over several seeds
#   make sta        the slowest path of the core, arc by arc, with its slack (TIMING.md).
#                   SEED=2, PERIOD=70 (ns) or FREQ=14 (MHz) change the question
# The last three need: pip install -r fpga/requirements.txt
#   make sta REPORT=fpga/sta_seed1.json    the same report from a saved run, without those tools
#   make sta-check  tests of the report's arithmetic. Needs only Python
#   make irq        interrupts: at every clock of a program, and at random times in random programs
#   make irq-bugs   planted interrupt bugs.   make irq-old   the older tests on the core with IRQ = 1
#   make two        two small computers with CAN nodes on one wire (CAN.md), without errors
#   make two-late   a burst of frames to a busy program: interrupts against polling
#   make two-errors, two-bugs, two-gates, two-timing    the rest of that page.
#                   The last two need the same Python packages
PY := python3 tools
N ?= 200
SEEDS ?= 10

FORMAL_IRQ := formal-irq formal-ram-irq formal-traps-irq formal-traps-ram-irq formal-irq-bugs

.PHONY: all demo setup tests random shrink shrink-bugs shrink-pairs reset mutants traps trap-bugs programs synth plot formal formal-ram formal-bugs formal-traps formal-traps-ram formal-trap-bugs soc soc-gates timing sta sta-check bitstream flash clean two two-errors two-bugs two-gates two-timing mkm-can formal-lu2 formal-ram-lu2 formal-bugs-lu2 formal-traps-lu2 formal-traps-ram-lu2 formal-trap-bugs-lu2 \
	irq irq-bugs irq-old two-late $(FORMAL_IRQ) $(FORMAL_IRQ:=-lu2)
all: tests traps random reset programs mutants trap-bugs irq irq-bugs irq-old synth soc

demo:
	@$(PY)/demo.py
setup:
	bash tools/setup.sh
tests:
	$(PY)/run_riscv_tests.py
random:
	$(PY)/random_compare.py $(N)
shrink:                             # make shrink SEED=7, after `make random` printed FAIL seed 7
	$(PY)/shrink.py $(SEED)
shrink-bugs:
	$(PY)/shrink.py bugs
shrink-pairs:                       # two bugs at once: does the short program show the same one? About 50 minutes
	$(PY)/shrink.py pairs 120
	$(PY)/shrink.py pairs alike
reset:
	$(PY)/reset.py
programs:
	$(PY)/programs.py
mutants:
	$(PY)/mutants.py
traps:
	$(PY)/traps.py
trap-bugs:
	$(PY)/traps.py bugs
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
formal-traps:
	$(PY)/formal.py traps
formal-traps-ram:
	$(PY)/formal.py traps-ram
formal-trap-bugs:
	$(PY)/formal.py trap-bugs
# The same checks on the setting of the computer with CAN.
formal-lu2 formal-ram-lu2 formal-bugs-lu2 formal-traps-lu2 formal-traps-ram-lu2 formal-trap-bugs-lu2:
	LOAD_USE=2 $(MAKE) $(@:-lu2=)
# And with an interrupt line that does what the solver likes. -lu2 comes last: formal-ram-irq-lu2.
formal-irq formal-ram-irq formal-traps-irq formal-traps-ram-irq:
	IRQ=1 $(MAKE) $(@:-irq=)
formal-irq-bugs:
	IRQ=1 $(PY)/formal.py irq-bugs
$(FORMAL_IRQ:=-lu2):
	LOAD_USE=2 $(MAKE) $(@:-lu2=)
irq:
	$(PY)/irq.py sweep
	$(PY)/irq.py random $(N)
irq-bugs:
	$(PY)/irq.py bugs
irq-old:
	$(PY)/irq.py old
soc:
	$(PY)/soc.py sim
	$(PY)/soc.py faults
	$(PY)/soc.py bugs
soc-gates:
	$(PY)/soc.py gates
timing:
	$(PY)/soc.py timing $(SEEDS)
sta:
	$(PY)/sta.py --seed $(or $(SEED),1) $(if $(REPORT),--report $(REPORT)) $(if $(PERIOD),--period $(PERIOD)) $(if $(FREQ),--freq $(FREQ))
sta-check:
	cd tools && python3 -m unittest test_sta
two two-late two-errors two-bugs two-gates two-timing: mkm-can
two:
	$(PY)/soc_can.py sim
two-late:
	$(PY)/soc_can.py late
two-errors:
	$(PY)/soc_can.py errors
two-bugs:
	$(PY)/soc_can.py bugs
two-gates:
	$(PY)/soc_can.py gates
two-timing:
	$(PY)/soc_can.py timing $(SEEDS)
mkm-can:                                # at the commit in ../can/Makefile
	@$(MAKE) -s -C ../can deps
# A board (BRINGUP.md). Seed 1 is one of the seeds that make 12 MHz.
BIN ?= build/soc/soc.bin
bitstream:
	$(PY)/soc.py timing 1
	yowasp-icepack build/soc/pnr-111-1.asc build/soc/soc.bin
flash:
	openFPGALoader -b ice40_generic $(BIN)
clean:
	rm -rf build
