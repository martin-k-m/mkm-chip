#!/usr/bin/env python3
"""Formal check of parts of the CAN node with yosys, yosys-smtbmc and z3.

  can_tx          never six equal bits in the stuffed region, recessive when idle
  can_bit_timing  inside a frame the sample points stay CLKS_PER_BIT +- SJW apart

Each is checked by a bounded search (bmc) from reset and by induction. Both passing means
the property holds for any number of clocks. The properties are in formal/*.vh.

Usage: python3 tools/formal.py          the design as it is
       python3 tools/formal.py bugs     planted bugs: each must give a counterexample
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "build", "formal")

# name: (top, sources, properties, parameter values, bmc steps, induction length)
CHECKS = {
    "tx": ("can_tx", ["can_tx", "can_crc15"], "can_tx_props", [None], 20, 4),
    "timing": ("can_bit_timing", ["can_bit_timing"], "can_timing_props", [12, 16, 25], 60, 60),
}

# (name, check, text that is there exactly once, replacement)
BUGS = [
    ("sender stuffs after 6 bits", "tx", "(run == 3'd5)", "(run == 3'd6)"),
    ("sender does not count the stuff bit in the next run", "tx",
     "run  <= 3'd1;\n        end else if (bit_start & busy)", "run  <= 3'd0;\n        end else if (bit_start & busy)"),
    ("sender: no stuff bit after the last CRC bit", "tx", "(stuffed | (state == S_CRC_DELIM))", "stuffed"),
    ("two synchronizations in one bit", "timing", "may     = ~synced & last;", "may     = last;"),
    ("a late edge moves the sample point by the whole error", "timing",
     "(phase > SJW) ? phase - SJW : {W{1'b0}}", "{W{1'b0}}"),
]


def build(name, check, value, helpers, edit=None, fast=False):
    top, sources, props, _, _, _ = CHECKS[check]
    os.makedirs(WORK, exist_ok=True)
    files = []
    for source in sources:
        with open(os.path.join(ROOT, "rtl", source + ".v")) as f:
            text = f.read()
        if source == top:
            if edit:
                if text.count(edit[0]) != 1:
                    sys.exit(f"formal: found {text.count(edit[0])} times, expected once: {edit[0]}")
                text = text.replace(*edit)
            with open(os.path.join(ROOT, "formal", props + ".vh")) as f:
                text = text.replace("endmodule", f.read() + "endmodule")
        files.append(os.path.join(WORK, f"{name}_{source}.v"))
        with open(files[-1], "w") as f:
            f.write(text)
    path = os.path.join(WORK, name)
    param = f"chparam -set CLKS_PER_BIT {value} {top}; " if value else ""
    script = (f"read_verilog -formal {'-DHELPERS' if helpers else ''} {'-DFAST' if fast else ''} {' '.join(files)}; {param}"
              f"prep -top {top} -flatten; memory_nordff; opt -full; dffunmap; write_smt2 -wires {path}.smt2")
    subprocess.run(["yosys", "-q", "-p", script], check=True)
    return path + ".smt2"


def solve(path, steps, induction=False):
    """steps: a number, or "first:last" to check the properties from step `first` on."""
    command = ["yosys-smtbmc", "-s", "z3", "--noprogress", "-t", str(steps), *(["-i"] if induction else []), path]
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=900).stdout
    except subprocess.TimeoutExpired:
        sys.exit(f"formal: the solver took more than 900 s on {path}")
    verdict = re.search(r"Status: (\w+)", out)
    if not verdict or verdict.group(1) not in ("PASSED", "FAILED"):
        sys.exit(f"formal: no verdict for {path}\n{out[-2000:]}")
    return verdict.group(1) == "PASSED", out


def design():
    ok = True
    for check, (_, _, _, values, steps, k) in CHECKS.items():
        for value in values:
            label = f"{check}{f' {value} clocks per bit' if value else ''}"
            path = build(f"{check}_{value}", check, value, helpers=False)
            bmc, out = solve(path, steps)
            print(f"{label:28} bmc, {steps} steps: {'holds' if bmc else 'BROKEN'}", flush=True)
            if not bmc:
                print("\n".join(line for line in out.splitlines() if "failed" in line.lower()))
            path = build(f"{check}_{value}_ind", check, value, helpers=True)
            base, _ = solve(path, max(k, 12))
            step, _ = solve(path, k, induction=True)
            print(f"{label:28} induction, k = {k}: base {'passes' if base else 'FAILS'}, "
                  f"step {'passes' if step else 'FAILS'}", flush=True)
            ok &= bmc and base and step
    if not ok:
        sys.exit("formal: not all properties hold")
    print("formal: all properties hold")


def bugs():
    missed = []
    for i, (name, check, old, new) in enumerate(BUGS):
        _, _, _, values, steps, _ = CHECKS[check]
        value = 16 if 16 in values else values[0]
        # The bug after the CRC shows only after a whole frame. There the search takes one bit
        # per clock and looks from step 30 on, which keeps the solver fast.
        deep = "CRC" in name
        path = build(f"bug{i}", check, value, False, (old, new), fast=deep)
        passed, _ = solve(path, "30:50" if deep else steps)
        print(f"{name:56} {'MISSED' if passed else 'counterexample found'}", flush=True)
        if passed:
            missed.append(name)
    if missed:
        sys.exit(f"formal: missed {missed}")


if __name__ == "__main__":
    bugs() if sys.argv[1:] == ["bugs"] else design()
