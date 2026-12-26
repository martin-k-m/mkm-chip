#!/usr/bin/env python3
"""Synthesize the async FIFO with yosys, print cell and flip-flop counts, fail on latches.

Two mappings: yosys generic cells, and an iCE40 mapping. Both are estimates: no place
and route, no timing analysis, no chip. Counts can differ between yosys versions.

Usage: python3 tools/fifo_synth.py     (needs yosys)
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = "rtl/async_fifo.v rtl/uart_tx.v rtl/uart_tx_fifo.v"


def cells(top, synth):
    """Run yosys for one top module and return {cell type: count}."""
    stat = f"build/stat_{top}_{synth.split()[0]}.json"
    # Latch check: after proc, and again after synth, because some latches only show up there.
    # synth_ice40 turns latches into LUTs, so for those the generic run (first) is the check.
    script = (f"read_verilog -sv {SOURCES}; hierarchy -check -top {top}; proc; "
              f"select -assert-none t:$*latch*; check -assert; "
              f"{synth} -top {top}; select -assert-none t:$*LATCH*; flatten; tee -q -o {stat} stat -json")
    done = subprocess.run(["yosys", "-q", "-p", script], cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"fifo_synth: yosys failed on {top}\n{done.stdout}{done.stderr}")
    with open(os.path.join(ROOT, stat)) as f:
        found = json.load(f)["design"]["num_cells_by_type"]
    if not found:
        sys.exit(f"fifo_synth: no cell counts found in {stat}")
    return found


def flops(found):
    return sum(count for name, count in found.items() if "DFF" in name)


def main():
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    version = subprocess.run(["yosys", "-V"], capture_output=True, text=True, check=True).stdout
    print(version.strip())
    for top, what in (("async_fifo", "16 words of 8 bits"), ("uart_tx_fifo", "FIFO plus uart_tx")):
        generic = cells(top, "synth")
        ice40 = cells(top, "synth_ice40")
        rams = sum(count for name, count in ice40.items() if name.startswith("SB_RAM"))
        print(f"{top} ({what}): {sum(generic.values())} generic cells, "
              f"{flops(generic)} of them flip-flops; iCE40 estimate: "
              f"{ice40.get('SB_LUT4', 0)} LUT4, {flops(ice40)} flip-flops, {rams} block RAM")
    print("fifo-synth: ok, no latches (a mapping estimate only: no place and route, no timing, no chip)")


if __name__ == "__main__":
    main()
