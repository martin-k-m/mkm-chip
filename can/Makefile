# CAN node. See README.md for what each target proves.
#   make deps       fetch mkm-can at a pinned commit into deps/
#   make all        everything below
MKM_CAN := 15f4c8a1a1960388b822a127bfb375d6bd2e3fa7

# freecores/can: the OpenCores CAN controller by Igor Mohor, LGPL 2.1 or later. Fetched for the test, not copied into this repository.
FREECORES_CAN := 470f0e7ab174dfef01a05f5d5ad01f28f6f4dc17
SEEDS ?= 10

# In CI, make regs runs in the workflow soc-can.
.PHONY: all deps regs deps-interop interop timing fce compare bus errors demo tolerance mutants synth adversarial formal clean errors-mutants errors-dense
all: regs fce compare bus errors interop demo tolerance mutants errors-dense errors-mutants synth adversarial formal

deps: deps/mkm-can/.fetched-$(MKM_CAN)
deps/mkm-can/.fetched-$(MKM_CAN):
	rm -rf deps/mkm-can
	git init -q deps/mkm-can
	git -C deps/mkm-can fetch -q --depth 1 https://github.com/martin-k-m/mkm-can.git $(MKM_CAN)
	git -C deps/mkm-can checkout -q FETCH_HEAD
	touch $@

deps-interop: deps/freecores-can/.fetched-$(FREECORES_CAN)
deps/freecores-can/.fetched-$(FREECORES_CAN):
	rm -rf deps/freecores-can
	git init -q deps/freecores-can
	git -C deps/freecores-can fetch -q --depth 1 https://github.com/freecores/can.git $(FREECORES_CAN)
	git -C deps/freecores-can checkout -q FETCH_HEAD
	touch $@

regs:
	python3 tools/regs.py
	python3 tools/regs.py mutants
fce:
	python3 tools/fce.py
	python3 tools/fce.py mutants
compare: deps
	python3 tools/compare.py
bus: deps
	python3 tools/bus.py
errors: deps
	python3 tools/errors.py
errors-dense: deps
	python3 tools/errors.py dense
errors-mutants: deps
	python3 tools/errors.py mutants
interop: interop-talk interop-errors interop-each
interop-%: deps deps-interop
	python3 tools/interop.py $*
demo: deps
	python3 tools/bus.py demo
tolerance: deps
	python3 tools/compare.py tolerance
	python3 tools/bus.py tolerance
mutants: deps
	python3 tools/mutants.py
synth:
	python3 tools/synth.py
# needs: pip install -r fpga/requirements.txt
timing:
	python3 tools/pnr.py $(SEEDS)
adversarial: deps
	python3 tools/adversarial.py
	python3 tools/adversarial.py mutants
formal:
	python3 tools/formal.py
	python3 tools/formal.py bugs
clean:
	rm -rf build deps
