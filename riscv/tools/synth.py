#!/usr/bin/env python3
"""Yosys: does the core synthesize, without latches, and about how big is it.

This is a mapping estimate. No place and route, no timing, no chip.
"""
import json

import rv

NO_LATCH = "select -assert-none t:$sr t:$dlatch t:$adlatch t:$dlatchsr t:$_SR_* t:$_*LATCH*"


def stat(script, name, predict=True):
    out = rv.BUILD / f"{name}.json"
    read = (f"read_verilog -sv {' '.join(map(str, rv.RTL))}; "
            f"hierarchy -check -top rv32_core -chparam PREDICT {int(predict)}")
    # No latches and no loops, in a run of its own so the counts below do not change.
    rv.run(["yosys", "-q", "-p", f"{read}; proc; {NO_LATCH}; flatten; check -assert; opt; {NO_LATCH}"])
    rv.run(["yosys", "-q", "-p", f"{read}; {script}; check -assert; tee -q -o {out} stat -json"])
    return json.loads(out.read_text())["design"]


def flops(cells):
    return sum(n for t, n in cells.items() if "DFF" in t)


def main():
    rv.BUILD.mkdir(exist_ok=True)
    generic = stat(f"synth -flatten -top rv32_core; {NO_LATCH}", "synth")
    cells = generic["num_cells_by_type"]
    print(f"generic gates: {generic['num_cells']} cells, {flops(cells)} of them flip-flops, no latches")
    ice = stat("synth_ice40 -top rv32_core", "ice40")["num_cells_by_type"]
    print(f"iCE40 mapping: {ice['SB_LUT4']} LUT4, {ice.get('SB_CARRY', 0)} carry, {flops(ice)} flip-flops, "
          f"{ice.get('SB_RAM40_4K', 0)} block RAMs")
    off = stat("synth -flatten -top rv32_core", "synth-off", False)
    ice_off = stat("synth_ice40 -top rv32_core", "ice40-off", False)["num_cells_by_type"]
    print(f"without the predictor: {off['num_cells']} generic cells, {flops(off['num_cells_by_type'])} flip-flops; "
          f"iCE40 {ice_off['SB_LUT4']} LUT4, {flops(ice_off)} flip-flops")
    print("the register file (31 x 32 bits) is 992 of the generic flip-flops; on iCE40 it goes to block RAM")


if __name__ == "__main__":
    main()
