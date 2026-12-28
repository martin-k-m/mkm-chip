# iCEBreaker, first hour. TOP is blink, uart or soc.
#   make sim            simulate all three (iverilog)
#   make synth          synthesize all three and print the cell counts (yosys)
#   make pnr            place and route (nextpnr)
#   make time           icetime's timing check. Fails on the soc, every time: see README.md
#   make pack           bitstreams (icepack). Does not run the icetime check
#   make flash TOP=blink   write one to the board (iceprog). Needs the board.
TOP  ?= blink
TOPS := blink uart soc
B    := build
SEED ?= 1

UART := ../../rtl/uart_tx.v ../../rtl/uart_rx.v
CORE := $(addprefix ../../riscv/rtl/,rv32_core.v rv32_alu.v rv32_decode.v rv32_regfile.v rv32_csr.v)
SRC_blink := blink.v
SRC_uart  := uart_echo.v $(UART)
SRC_soc   := soc_top.v ../../riscv/fpga/soc.v $(UART) $(CORE)
HEX := ../../riscv/sw/soc/hello.hex

all: sim synth pnr time pack

sim: $(TOPS:%=sim-%)
sim-blink: tb_blink.v $(SRC_blink) | $(B)
	iverilog -g2012 -Wno-timescale -s tb_blink -o $(B)/tb_blink $^
	vvp -n $(B)/tb_blink
sim-uart: tb_uart_echo.v $(SRC_uart) | $(B)
	iverilog -g2012 -Wno-timescale -s tb_uart_echo -o $(B)/tb_uart $^
	vvp -n $(B)/tb_uart
sim-soc: tb_soc_top.v $(SRC_soc) | $(B)
	iverilog -g2012 -Wno-timescale -s tb_soc_top -o $(B)/tb_soc $^
	vvp -n $(B)/tb_soc

$(B):
	mkdir -p $@

define SYNTH
$(B)/$(1).json: $$(SRC_$(1)) $(2) | $(B)
	yosys -q -l $(B)/$(1).yosys.log -p "read_verilog -defer -sv $$(SRC_$(1)); synth_ice40 -top top_$(1) -json $$@; tee -q -o $(B)/$(1).stat stat"
endef
$(eval $(call SYNTH,blink,))
$(eval $(call SYNTH,uart,))
$(eval $(call SYNTH,soc,$(HEX)))

# Without this a failed nextpnr leaves its .asc behind, and the next run packs it.
.DELETE_ON_ERROR:

# nextpnr stops with an error if 12 MHz is not met. Do not add --timing-allow-fail
# to get a bitstream: try another seed (rm build/soc.asc; make pnr SEED=2) and read the
# report. icetime (make time) is stricter and fails on the soc: see README.md.
$(B)/%.asc: $(B)/%.json icebreaker.pcf
	nextpnr-ice40 -q --up5k --package sg48 --pcf icebreaker.pcf --freq 12 --seed $(SEED) \
	    --json $< --asc $@ --report $(B)/$*.report.json --log $(B)/$*.pnr.log
$(B)/%.rpt: $(B)/%.asc
	icetime -d up5k -P sg48 -c 12 -mtr $@.part $<
	mv $@.part $@
$(B)/%.bin: $(B)/%.asc
	icepack $< $@

synth: $(TOPS:%=$(B)/%.json)
	@for t in $(TOPS); do echo "== $$t"; grep -E 'SB_|Number of cells|cells$$' $(B)/$$t.stat; done
pnr: $(TOPS:%=$(B)/%.asc)
	@for t in $(TOPS); do echo "== $$t"; grep -E 'ICESTORM_(LC|RAM):' $(B)/$$t.pnr.log; grep 'Max frequency' $(B)/$$t.pnr.log | tail -1; done
time: $(TOPS:%=$(B)/%.rpt)
	@for t in $(TOPS); do echo "== $$t"; grep 'Total path delay' $(B)/$$t.rpt; done
pack: $(TOPS:%=$(B)/%.bin)

flash: $(B)/$(TOP).bin
	iceprog $<

clean:
	rm -rf $(B)

.PHONY: all sim synth pnr time pack flash clean $(TOPS:%=sim-%)
.SECONDARY:
