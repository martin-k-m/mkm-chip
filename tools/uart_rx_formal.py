#!/usr/bin/env python3
"""Formal check of rtl/uart_rx.v against a sender whose baud rate is off, with yosys and z3.

The properties and the sender model are in formal/uart_rx_props.vh. The sender keeps each
bit on the line for BIT_MIN to BIT_MAX receiver clocks, chosen bit by bit. With
T = CLKS_PER_BIT // 2 + 9 * CLKS_PER_BIT (the clock of the stop bit sample) the range is
BIT_MIN = T // 10 + 1 to BIT_MAX = T // 9.

Usage: python3 tools/uart_rx_formal.py proof    induction: holds for any number of clocks
       python3 tools/uart_rx_formal.py limits   a sender one clock outside the range must fail
       python3 tools/uart_rx_formal.py covers   can the interesting cases happen at all?
       python3 tools/uart_rx_formal.py bugs     planted bugs: each must be noticed
Needs yosys, yosys-smtbmc and z3 on the PATH.
"""
import os
import re
import subprocess
import sys

from fifo_formal import ROOT, WORK, replace_once, solve

K = 4                                        # length of the induction step
BASE_STEPS = 12                              # base case of the induction
SIZES = [int(a) for a in os.environ.get("RX_SIZES", "8,16,32,100,868").split(",")]                # CLKS_PER_BIT; 868 is 115200 baud at 100 MHz
LIMIT_SIZES = [8, 16, 32, 100]
COVER_SIZE = 100                             # one of SIZES, with a short and a long bit that differ
BUG_SIZE = 8

# name, text to find once, new text. Two that are not here, because this proof cannot see
# them: a data bit sampled one clock late (still inside the bit for these senders), and a
# stop bit that is not checked (the sender model never sends a low stop bit).
BUGS = [
    ("half-bit wait one clock long", "HALF_WAIT - 1;", "HALF_WAIT;"),
    ("bit time one clock long", "CLKS_PER_BIT - 1;\n    end", "CLKS_PER_BIT;\n    end"),
    ("seven data bits", "(bit_idx == 3'd7)", "(bit_idx == 3'd6)"),
    ("bytes arrive MSB first", "shift   <= {sync1, shift[7:1]};", "shift   <= {shift[6:0], sync1};"),
    ("no stop bit state", "if (bit_idx == 3'd7) state <= S_STOP;", "if (bit_idx == 3'd7) state <= S_IDLE;"),
    ("start bit check inverted", "if (sync1 && (look || low_stop))", "if (!sync1 && (look || low_stop))"),
    ("frame error on a good stop bit", "if (sync1) begin\n                            valid", "if (!sync1) begin\n                            valid"),
]


def bit_range(cpb):
    last_look = cpb // 2 + 9 * cpb
    return last_look // 10 + 1, last_look // 9


def lower():
    """Newer versions of yosys keep an assert in a cell that write_smt2 leaves out, until it is lowered."""
    out = subprocess.run(["yosys", "-V"], capture_output=True, text=True, check=True).stdout
    version = tuple(map(int, re.search(r"Yosys (\d+)\.(\d+)", out).groups()))
    return "async2sync; chformal -lower; " if version >= (0, 40) else ""


def build(name, cpb, lo, hi, helpers=False, edit=None, no_pause=False, short_long=False):
    os.makedirs(WORK, exist_ok=True)
    with open(os.path.join(ROOT, "rtl", "uart_rx.v")) as f:
        rtl = f.read()
    if edit:
        rtl = replace_once(rtl, *edit)
    with open(os.path.join(ROOT, "formal", "uart_rx_props.vh")) as f:
        rtl = replace_once(rtl, "endmodule", f.read() + "endmodule")
    path = os.path.join(WORK, "rx_" + name)
    with open(path + ".v", "w") as f:
        f.write(rtl)
    flags = f"-DBIT_MIN={lo} -DBIT_MAX={hi}" + (" -DHELPERS" if helpers else "") + (" -DNO_PAUSE" if no_pause else "")
    flags += " -DSHORT_LONG" if short_long else ""
    script = (f"read_verilog -formal {flags} {path}.v; chparam -set CLKS_PER_BIT {cpb} uart_rx; "
              f"prep -flatten -top uart_rx; {lower()}opt -full; dffunmap; "
              f"write_smt2 -wires {path}.smt2")
    done = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"uart_rx_formal: yosys failed on {name}\n{done.stdout}{done.stderr}")
    with open(path + ".smt2") as f:
        if "yosys-smt2-assert" not in f.read():
            sys.exit(f"uart_rx_formal: no property left in {path}.smt2, so a proof would say nothing")
    return path


def names(out):
    found = []
    for line in out.splitlines():
        if "Assert failed" in line:
            name = line.split(": ")[-1].split(" (")[0].split(".")[-1]
            if name not in found:
                found.append(name)
    return found


def check_proof():
    ok = True
    for cpb in SIZES:
        lo, hi = bit_range(cpb)
        path = build(f"proof_{cpb}", cpb, lo, hi, helpers=True)
        base, _, out1, t1 = solve(path, BASE_STEPS)
        step, _, out2, t2 = solve(path, K, ["-i"])
        ok &= base and step
        print(f"induction  {cpb:3} clocks per bit, sender bits of {lo} to {hi} clocks: base case "
              f"{'passes' if base else 'FAILS'}, step (k = {K}) {'passes' if step else 'FAILS'} ({t1 + t2:.0f} s)"
              + ("" if base and step else f" {names(out1 + out2)}"))
    return ok


def check_limits():
    """A sender one clock outside the range, with every bit that long: there must be a counterexample."""
    ok = True
    for cpb in LIMIT_SIZES:
        lo, hi = bit_range(cpb)
        for length in (lo - 1, hi + 1):
            steps = 22 * length + 8                      # two frames
            path = build(f"limit_{cpb}_{length}", cpb, length, length, no_pause=True)
            passed, step, out, seconds = solve(path, steps)
            ok &= not passed
            print(f"limit      {cpb:3} clocks per bit, every bit {length:3} clocks: "
                  + (f"nothing found in {steps} steps  UNEXPECTED" if passed else f"{'+'.join(names(out))} at step {step}")
                  + f" ({seconds:.0f} s)")
    return ok


def check_covers():
    lo, hi = bit_range(COVER_SIZE)
    path = build("covers", COVER_SIZE, lo, hi, no_pause=True, short_long=True)
    steps = 21 * hi + 8
    passed, _, out, seconds = solve(path, steps, ["-c"])
    for line in out.splitlines():
        if "Reached cover" in line or "Unreached cover" in line:
            print("cover     ", line.split("##")[-1].strip())
    print(f"           ({seconds:.0f} s, {COVER_SIZE} clocks per bit, sender bits of {lo} to {hi} clocks)")
    return passed


def check_bugs():
    ok = True
    lo, hi = bit_range(BUG_SIZE)
    steps = 22 * hi + 8
    for i, (name, find, new) in enumerate(BUGS):
        path = build(f"bug_{i}", BUG_SIZE, lo, hi, edit=(find, new), no_pause=True)
        passed, step, out, seconds = solve(path, steps)
        ok &= not passed
        print(f"{name:40} " + (f"nothing found in {steps} steps" if passed else f"{'+'.join(names(out))} at step {step}")
              + f" ({seconds:.0f} s){'  UNEXPECTED' if passed else ''}")
    return ok


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    commands = {"proof": check_proof, "limits": check_limits, "covers": check_covers, "bugs": check_bugs}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    good = commands[sys.argv[1]]()
    print(f"uart_rx_formal: {sys.argv[1]} {'ok' if good else 'FAILED'}")
    sys.exit(0 if good else 1)
