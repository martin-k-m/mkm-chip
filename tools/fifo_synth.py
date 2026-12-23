#!/usr/bin/env python3
"""Synthesize the async FIFO with yosys, print cell and flip-flop counts, fail on latches.

Two mappings: yosys generic cells, and an iCE40 mapping. Both are estimates: no place
and route, no timing analysis, no chip. Counts can differ between yosys versions.

Usage: python3 tools/fifo_synth.py     (needs yosys)
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = "rtl/async_fifo.v rtl/uart_tx.v rtl/uart_tx_fifo.v"
CELL = re.compile(r"^\s+(\$\S+|SB_\S+)\s+(\d+)\s*$", re.MULTILINE)


def cells(top, synth):
    """Run yosys for one top module and return {cell type: count}."""
    stat = f"build/stat_{top}_{synth.split()[0]}.txt"
    script = (f"read_verilog -sv {SOURCES}; hierarchy -check -top {top}; proc; check -assert; "
              f"{synth} -top {top}; flatten; tee -o {stat} stat")
    subprocess.run(["yosys", "-q", "-p", script], cwd=ROOT, check=True, capture_output=True)
    with open(os.path.join(ROOT, stat)) as f:
        found = {name: int(count) for name, count in CELL.findall(f.read())}
    if not found:
        sys.exit(f"fifo_synth: no cell counts found in {stat}")
    if any("LATCH" in name.upper() for name in found):
        sys.exit(f"fifo_synth: a latch was inferred in {top}")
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
