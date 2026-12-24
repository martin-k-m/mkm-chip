#!/usr/bin/env python3
"""yosys iCE40 cell counts. Fails on latches. An estimate: no place and route, no timing, no chip."""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = "rtl/can_crc15.v rtl/can_btl.v rtl/can_txser.v rtl/can_bsp.v rtl/can_fce.v rtl/can_node.v"
CELL = re.compile(r"^\s+(SB_\S+)\s+(\d+)\s*$", re.MULTILINE)


def main():
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    print(subprocess.run(["yosys", "-V"], capture_output=True, text=True, check=True).stdout.strip())
    for top in ("can_btl", "can_txser", "can_bsp", "can_fce", "can_node"):
        stat = f"build/stat_{top}.txt"
        script = (f"read_verilog {SOURCES}; hierarchy -check -top {top}; proc; check -assert; "
                  f"select -assert-none t:$dlatch; synth_ice40 -top {top}; tee -o {stat} stat")
        subprocess.run(["yosys", "-q", "-p", script], cwd=ROOT, check=True)
        with open(os.path.join(ROOT, stat)) as f:
            cells = {name: int(count) for name, count in CELL.findall(f.read())}
        flops = sum(count for name, count in cells.items() if name.startswith("SB_DFF"))
        if not flops or not cells.get("SB_LUT4"):
            sys.exit(f"synth: no cell counts for {top}")
        print(f"{top:9} {cells['SB_LUT4']:4} LUT4  {flops:4} flip-flops  {cells.get('SB_CARRY', 0):3} carry cells")
    print("synth: ok, no latches")


if __name__ == "__main__":
    main()
