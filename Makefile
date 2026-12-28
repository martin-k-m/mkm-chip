# mkm-chip: simulate, synthesize-check and mutate a small UART. Plain make.
#   make sim        run the testbench at four bit widths (Icarus Verilog)
#   make synth      yosys: synthesize, report cells, fail on latches or unresolved problems
#   make mutation   plant 13 deliberate bugs, one at a time; 12 must make `sim` fail
#   make wave       one run that writes build/uart.vcd for a waveform viewer
SIM := iverilog -g2005-sv -Wall
SRC := rtl/uart_tx.v rtl/uart_rx.v
BUILD := build
CPBS := 4 8 16 100

.PHONY: sim synth mutation wave clean
sim:
	@mkdir -p $(BUILD)
	@bad=0; for c in $(CPBS); do \
	  rm -f $(BUILD)/sim_$$c; \
	  $(SIM) -Ptb_uart.CPB=$$c -o $(BUILD)/sim_$$c $(SRC) tb/tb_uart.v 2>$(BUILD)/sim_$$c.err \
	    || { cat $(BUILD)/sim_$$c.err; bad=1; continue; }; \
	  vvp -n $(BUILD)/sim_$$c | tee $(BUILD)/sim_$$c.log | grep -E "FAIL|ALL PASSED|info"; \
	  grep -q "ALL PASSED" $(BUILD)/sim_$$c.log || bad=1; \
	done; \
	if [ $$bad = 0 ]; then echo "sim: all bit widths passed"; else echo "sim: FAILED"; exit 1; fi

wave:
	@mkdir -p $(BUILD)
	$(SIM) -DWAVE -Ptb_uart.CPB=16 -o $(BUILD)/wave $(SRC) tb/tb_uart.v tb/dump.v
	vvp -n $(BUILD)/wave | tail -2

# No latches and no loops: the first yosys run below looks after proc and again after
# flatten and opt, and the synth runs look once more on the gates. The cell types are
# listed by name, because a pattern like *latch* also matches a module named latch_sync.
NO_LATCH := select -assert-none t:\$$sr t:\$$dlatch t:\$$adlatch t:\$$dlatchsr t:\$$_SR_* t:\$$_*LATCH*

synth:
	@mkdir -p $(BUILD)
	yosys -q -p "read_verilog -sv $(SRC); hierarchy -check; proc; $(NO_LATCH); flatten; check -assert; opt; $(NO_LATCH)"
	yosys -q -l $(BUILD)/synth.log -p "read_verilog -sv $(SRC); hierarchy -check; proc; check -assert; synth -top uart_tx; $(NO_LATCH); stat" >/dev/null
	@grep -E "Number of cells|\\$$_|DFF|Chip area" $(BUILD)/synth.log | head -20
	yosys -q -l $(BUILD)/synth_rx.log -p "read_verilog -sv $(SRC); hierarchy -check; proc; check -assert; synth -top uart_rx; $(NO_LATCH); stat" >/dev/null
	@grep -E "Number of cells" $(BUILD)/synth_rx.log | head -3
	@yosys -q -l $(BUILD)/ice40.log -p "read_verilog -sv $(SRC); hierarchy -check; synth_ice40 -top uart_tx; stat" >/dev/null 2>&1 && grep -E "SB_LUT4|SB_DFF" $(BUILD)/ice40.log | tail -4 | sed 's/^/uart_tx on iCE40 (estimate): /' || true
	@yosys -q -l $(BUILD)/ice40rx.log -p "read_verilog -sv $(SRC); hierarchy -check; synth_ice40 -top uart_rx; stat" >/dev/null 2>&1 && grep -E "SB_LUT4|SB_DFF" $(BUILD)/ice40rx.log | tail -5 | sed 's/^/uart_rx on iCE40 (estimate): /' || true
	@echo "synth: ok (a mapping estimate only: no place and route, no timing, no chip)"

mutation:
	python3 tools/mutation-check.py

clean:
	rm -rf $(BUILD)

# ---- async FIFO between two clocks ------------------------------------------
#   make fifo           sim, synth and planted bugs for the FIFO
#   make fifo-sim       random clocks and stalls, with and without wire delay, depth 4 and 16
#   make fifo-synth     yosys: cell and flip-flop counts, fail on latches
#   make fifo-mutation  plant 6 bugs in the FIFO, check which ones are noticed
#   make plot           draw docs/img/async-fifo.svg from a simulation
FIFO_AWS := 2 4

.PHONY: fifo fifo-sim fifo-synth fifo-mutation plot
fifo: fifo-sim fifo-synth fifo-mutation

fifo-sim:
	@mkdir -p $(BUILD)
	@bad=0; for aw in $(FIFO_AWS); do \
	  $(SIM) -Wno-timescale -Ptb_async_fifo.AW=$$aw -o $(BUILD)/fifo_$$aw rtl/async_fifo.v tb/tb_async_fifo.v || exit 1; \
	  for delay in "" +SKEW; do \
	    vvp -n $(BUILD)/fifo_$$aw $$delay > $(BUILD)/fifo.log; \
	    grep -E "FAIL|ALL PASSED|info" $(BUILD)/fifo.log; \
	    grep -q "ALL PASSED" $(BUILD)/fifo.log || bad=1; \
	  done; \
	done; \
	$(SIM) -Wno-timescale -o $(BUILD)/uart_tx_fifo rtl/async_fifo.v rtl/uart_tx_fifo.v $(SRC) tb/tb_uart_tx_fifo.v || exit 1; \
	vvp -n $(BUILD)/uart_tx_fifo > $(BUILD)/fifo.log; \
	grep -E "FAIL|ALL PASSED" $(BUILD)/fifo.log; \
	grep -q "ALL PASSED" $(BUILD)/fifo.log || bad=1; \
	if [ $$bad = 0 ]; then echo "fifo-sim: all passed"; else echo "fifo-sim: FAILED"; exit 1; fi

fifo-synth:
	python3 tools/fifo_synth.py

fifo-mutation:
	python3 tools/fifo_mutation_check.py

plot:
	python3 tools/plot_fifo.py

# ---- what the FIFO testbenches reach -------------------------------------------
#   make fifo-random    second testbench of the top module: pauses, resets in traffic
#   make fifo-coverage  which cases each testbench reaches, and the holes that are left
#   make fifo-coverage-bugs  shows that both can fail
.PHONY: fifo-random fifo-coverage fifo-coverage-bugs
fifo-random:
	@mkdir -p $(BUILD)
	@bad=0; for size in "2 4" "4 8"; do set -- $$size; \
	  $(SIM) -Wno-timescale -s tb_uart_tx_fifo_random -Ptb_uart_tx_fifo_random.AW=$$1 -Ptb_uart_tx_fifo_random.CPB=$$2 \
	    -o $(BUILD)/top_random rtl/async_fifo.v rtl/uart_tx_fifo.v $(SRC) tb/tb_uart_tx_fifo_random.v || exit 1; \
	  vvp -n $(BUILD)/top_random > $(BUILD)/top_random.log; \
	  grep -E "FAIL|ALL PASSED" $(BUILD)/top_random.log; \
	  grep -q "ALL PASSED" $(BUILD)/top_random.log || bad=1; \
	done; \
	if [ $$bad = 0 ]; then echo "fifo-random: all passed"; else echo "fifo-random: FAILED"; exit 1; fi

fifo-coverage:
	python3 tools/fifo_coverage.py

fifo-coverage-bugs:
	python3 tools/fifo_coverage.py selftest
	python3 tools/fifo_coverage.py bugs

# ---- formal check of the FIFO with the transmitter behind it ---------------------
#   make formal-top         induction: bytes on the pin are the bytes that went in
#   make formal-top-covers  the interesting cases can happen under the same assumptions
#   make formal-top-bugs    11 planted bugs, each one must be noticed on the pin or on ready
.PHONY: formal-top formal-top-covers formal-top-bugs
formal-top:
	python3 tools/uart_fifo_formal.py proof

formal-top-covers:
	python3 tools/uart_fifo_formal.py covers

formal-top-bugs:
	python3 tools/uart_fifo_formal.py bugs

# ---- formal check of the receiver against a sender with another baud rate -----
#   make formal-rx         induction: every byte arrives once, with no framing error
#   make formal-rx-limits  a sender one clock outside the range must fail
#   make formal-rx-covers  shortest and longest bits, and two frames with no pause
#   make formal-rx-bugs    7 planted bugs, each one must be noticed
.PHONY: formal-rx formal-rx-limits formal-rx-covers formal-rx-bugs
formal-rx:
	python3 tools/uart_rx_formal.py proof

formal-rx-limits:
	python3 tools/uart_rx_formal.py limits

formal-rx-covers:
	python3 tools/uart_rx_formal.py covers

formal-rx-bugs:
	python3 tools/uart_rx_formal.py bugs

# ---- formal check of the FIFO (yosys, yosys-smtbmc, z3) ----------------------
#   make formal         properties of the FIFO: bounded search, covers, induction
#   make formal-bugs    planted bugs: which ones give a counterexample
#   make formal-trace   find the counterexample for the figure again
#   make formal-plot    draw docs/img/fifo-counterexample.svg from the saved trace
.PHONY: formal formal-bugs formal-trace formal-plot
formal:
	python3 tools/fifo_formal.py design

formal-bugs:
	python3 tools/fifo_formal.py bugs

formal-trace:
	python3 tools/fifo_formal.py trace

formal-plot:
	python3 tools/plot_formal.py

# ---- SystemVerilog assertions on the FIFO (Verilator) ------------------------
#   make sva            testbench with 14 concurrent assertions, bound from outside
#   make sva-bugs       15 planted bugs: which assertion notices each one
#   make sva-practice   checks your own three assertions in tb/sv/practice/my_props.sv
#   make sva-probes     what iverilog, yosys and Verilator do with each construct
.PHONY: sva sva-bugs sva-practice sva-practice-selftest sva-probes
sva:
	python3 tb/sv/check.py design

sva-bugs:
	python3 tb/sv/check.py bugs

sva-practice:
	python3 tb/sv/check.py practice

sva-practice-selftest:
	python3 tb/sv/check.py selftest

sva-probes:
	python3 tb/sv/probes/run_probes.py
