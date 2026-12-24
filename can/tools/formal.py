#!/usr/bin/env python3
"""Formal check of parts of the CAN node with yosys, yosys-smtbmc and z3.

  can_txser       never six equal bits in the stuffed region, recessive after it
  can_btl         inside a frame the sample points stay CLKS_PER_BIT +- SJW apart
  can_bsp         a bus-off node never pulls the bus low, an error-passive node answers an error with
                  recessive bits only, and any other flag is 6 dominant bits, then a recessive one
  can_fce         the error counters change only by the CAN rules, bus-off ends only after 128 groups of
                  11 recessive bits, and a node that is alone on the bus never gets to bus-off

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
    "tx": ("can_txser", ["can_txser", "can_crc15"], "can_txser_props", [None], 20, 4),
    "timing": ("can_btl", ["can_btl"], "can_timing_props", [12, 16, 25], 60, 4),
    "fce": ("can_fce", ["can_fce"], "can_fce_props", [None], 50, 2),
    "bsp": ("can_bsp", ["can_bsp", "crc_any"], "can_bsp_props", [None], 30, 3),
}

# (name, check, text that is there exactly once, replacement)
BUGS = [
    ("sender stuffs after 6 bits", "tx", "(run == 3'd5)", "(run == 3'd6)"),
    ("sender does not count the stuff bit in the next run", "tx",
     "last  <= ~last;\n            run   <= 3'd1;", "last  <= ~last;\n            run   <= 3'd0;"),
    ("sender: no stuff bit after the last CRC bit", "tx", "(run == 3'd5);", "(run == 3'd5) & (field != F_END);"),
    ("two synchronizations in one bit", "timing", "may   = last_sample & ~synced;", "may   = last_sample;"),
    ("a late edge moves the sample point by the whole error", "timing",
     "(q > jump) ? q - jump : 6'd0", "6'd0"),
    ("protocol: bus-off does not stop the pin", "bsp", "tx       <= bus_off | ", "tx       <= "),
    ("protocol: a passive node sends a dominant error flag", "bsp", "(wrong & passive) ? S_PASSIVE_FLAG : S_FLAG", "S_FLAG"),
    ("protocol: an error flag of 7 bits", "bsp", "quiet ? 6'd7 : 6'd5", "quiet ? 6'd7 : 6'd6"),
    ("counters: no exception for a missing ACK", "fce", "~(no_ack & passive)", "1'b1"),
    ("counters: a sender's error can count for the receive counter", "fce", "rx_1 = ~is_tx & err", "rx_1 = err"),
    ("counters: the receive counter runs over", "fce", "(rx_1 | rx_8) & ~rec[7]", "(rx_1 | rx_8)"),
    ("counters: goes below 0", "fce", "ok & is_tx & (tec != 9'd0)", "ok & is_tx"),
    ("counters: back from bus-off at once", "fce", "groups == 7'd127", "groups == 7'd0"),
]


def lower():
    """Newer versions of yosys keep an assert in a cell that write_smt2 leaves out, until it is lowered."""
    major, minor = re.search(r"Yosys (\d+)\.(\d+)", subprocess.run(["yosys", "-V"], capture_output=True, text=True,
                                                                  check=True).stdout).groups()
    return "async2sync; chformal -lower; " if (int(major), int(minor)) >= (0, 40) else ""


LOWER = lower()


def build(name, check, value, helpers, edit=None, fast=False):
    top, sources, props, _, _, _ = CHECKS[check]
    os.makedirs(WORK, exist_ok=True)
    files = []
    for source in sources:
        with open(os.path.join(ROOT, "formal" if source == "crc_any" else "rtl", source + ".v")) as f:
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
              f"prep -top {top} -flatten; {LOWER}memory_nordff; opt -full; dffunmap; write_smt2 -wires {path}.smt2")
    subprocess.run(["yosys", "-q", "-p", script], check=True)
    with open(path + ".smt2") as f:
        if "yosys-smt2-assert" not in f.read():
            sys.exit(f"formal: no property left in {path}.smt2, so a proof would say nothing")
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
        # From reset, a flag needs more bits than the clean search has time for. A bug is found much faster.
        passed, _ = solve(path, "30:50" if deep else 44 if check == "bsp" else steps)
        print(f"{name:56} {'MISSED' if passed else 'counterexample found'}", flush=True)
        if passed:
            missed.append(name)
    if missed:
        sys.exit(f"formal: missed {missed}")


if __name__ == "__main__":
    bugs() if sys.argv[1:] == ["bugs"] else design()
