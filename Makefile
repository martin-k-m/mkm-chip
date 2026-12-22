# rtl-uart: simulate, synthesize-check and mutate a small UART. Plain make.
#   make sim        run the testbench at four bit widths (Icarus Verilog)
#   make synth      yosys: synthesize, report cells, fail on latches or unresolved problems
#   make mutation   plant 12 deliberate bugs, one at a time; 11 must make `sim` fail
#   make wave       one run that writes build/uart.vcd for a waveform viewer
SIM := iverilog -g2005-sv -Wall
SRC := rtl/uart_tx.v rtl/uart_rx.v
BUILD := build
CPBS := 4 8 16 100

.PHONY: sim synth mutation wave clean
sim:
	@mkdir -p $(BUILD)
	@bad=0; for c in $(CPBS); do \
	  $(SIM) -Ptb_uart.CPB=$$c -o $(BUILD)/sim_$$c $(SRC) tb/tb_uart.v 2>/dev/null; \
	  vvp -n $(BUILD)/sim_$$c | tee $(BUILD)/sim_$$c.log | grep -E "FAIL|ALL PASSED|info"; \
	  grep -q "ALL PASSED" $(BUILD)/sim_$$c.log || bad=1; \
	done; \
	if [ $$bad = 0 ]; then echo "sim: all bit widths passed"; else echo "sim: FAILED"; exit 1; fi

wave:
	@mkdir -p $(BUILD)
	$(SIM) -DWAVE -Ptb_uart.CPB=16 -o $(BUILD)/wave $(SRC) tb/tb_uart.v tb/dump.v
	vvp -n $(BUILD)/wave | tail -2

synth:
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/synth.log -p "read_verilog -sv $(SRC); hierarchy -check; proc; check -assert; synth -top uart_tx; stat" >/dev/null
	@grep -E "Number of cells|\\$$_|DFF|Chip area" $(BUILD)/synth.log | head -20
	@! grep -Eq '^ +\$$_?(DLATCH|dlatch)' $(BUILD)/synth.log || { echo "synth: a latch was inferred"; exit 1; }
	yosys -q -l $(BUILD)/synth_rx.log -p "read_verilog -sv $(SRC); hierarchy -check; proc; check -assert; synth -top uart_rx; stat" >/dev/null
	@grep -E "Number of cells" $(BUILD)/synth_rx.log | head -3
	@! grep -Eq '^ +\$$_?(DLATCH|dlatch)' $(BUILD)/synth_rx.log || { echo "synth: a latch was inferred"; exit 1; }
	@yosys -q -l $(BUILD)/ice40.log -p "read_verilog -sv $(SRC); hierarchy -check; synth_ice40 -top uart_tx; stat" >/dev/null 2>&1 && grep -E "SB_LUT4|SB_DFF" $(BUILD)/ice40.log | tail -4 | sed 's/^/uart_tx on iCE40 (estimate): /' || true
	@yosys -q -l $(BUILD)/ice40rx.log -p "read_verilog -sv $(SRC); hierarchy -check; synth_ice40 -top uart_rx; stat" >/dev/null 2>&1 && grep -E "SB_LUT4|SB_DFF" $(BUILD)/ice40rx.log | tail -4 | sed 's/^/uart_rx on iCE40 (estimate): /' || true
	@echo "synth: ok (a mapping estimate only: no place and route, no timing, no chip)"

mutation:
	python3 tools/mutation-check.py

clean:
	rm -rf $(BUILD)
