#!/usr/bin/env python3
"""yosys iCE40 cell counts. Fails on latches. An estimate: no place and route, no timing, no chip."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = "rtl/can_crc15.v rtl/can_btl.v rtl/can_txser.v rtl/can_bsp.v rtl/can_fce.v rtl/can_node.v"
NO_LATCH = "select -assert-none t:$sr t:$dlatch t:$adlatch t:$dlatchsr t:$_SR_* t:$_*LATCH*"


def main():
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    print(subprocess.run(["yosys", "-V"], capture_output=True, text=True, check=True).stdout.strip())
    for top in ("can_btl", "can_txser", "can_bsp", "can_fce", "can_node"):
        stat = f"build/stat_{top}.json"
        read = f"read_verilog {SOURCES}; hierarchy -check -top {top}; proc"
        # No latches and no loops, in a run of its own so the mapping below does not change.
        # opt is where a "flip-flop" that never changes on the clock turns out to be a latch.
        check = f"{read}; {NO_LATCH}; flatten; check -assert; opt; {NO_LATCH}"
        subprocess.run(["yosys", "-q", "-p", check], cwd=ROOT, check=True)
        script = f"{read}; check -assert; synth_ice40 -top {top}; tee -q -o {stat} stat -json"
        subprocess.run(["yosys", "-q", "-p", script], cwd=ROOT, check=True)
        with open(os.path.join(ROOT, stat)) as f:
            cells = json.load(f)["design"]["num_cells_by_type"]
        flops = sum(count for name, count in cells.items() if name.startswith("SB_DFF"))
        if not flops or not cells.get("SB_LUT4"):
            sys.exit(f"synth: no cell counts for {top}")
        print(f"{top:9} {cells['SB_LUT4']:4} LUT4  {flops:4} flip-flops  {cells.get('SB_CARRY', 0):3} carry cells")
    print("synth: ok, no latches")


if __name__ == "__main__":
    main()
