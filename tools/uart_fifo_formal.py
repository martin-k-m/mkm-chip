#!/usr/bin/env python3
"""Formal check of rtl/uart_tx_fifo.v (FIFO plus transmitter) with yosys and z3.

The properties are in formal/uart_tx_fifo_props.vh. They follow a byte from the input
port to the `tx` pin. The FIFO inside also gets its own properties and helper facts from
formal/async_fifo_props.vh, so the proof covers both at once.

Usage: python3 tools/uart_fifo_formal.py proof     induction: holds for any number of steps
       python3 tools/uart_fifo_formal.py covers    can the interesting cases happen at all?
       python3 tools/uart_fifo_formal.py bugs      planted bugs: each must be noticed
Needs yosys, yosys-smtbmc and z3 on the PATH.
"""
import os
import re
import subprocess
import sys

from fifo_formal import ROOT, WORK, replace_once, solve

K = 4                # length of the induction step
BASE_STEPS = 12      # base case of the induction; K steps would be enough
COVER_STEPS = 360    # 8 frames of 10 bits, 2 clocks per bit, 2 steps per clock, and some room
SHORT_STEPS = 30     # self-test of the covers: enough to fill the design
BUG_STEPS = 260      # a planted bug must show within this many steps
SIZES = [(2, 2), (2, 4), (2, 16), (4, 16)]     # (AW, CLKS_PER_BIT) of the proof

COVERS = ["byte_refused", "design_holds_max", "followed_byte_sent", "next_frame_follows",
          "pointers_wrap"]
FULL_COVERS = ["byte_refused", "design_holds_max"]     # the two that need a full FIFO

# Signals that the scratch copies bring out to the top: (width, name in the props, source)
FIFO_OUT = [("", "pick"), ("", "w_arrived"), ("", "ready"), ("[AW+1:0]", "words_in"),
            ("[AW+1:0]", "words_out"), ("", "followed"), ("", "came_out"),
            ("[AW+1:0]", "its_number"), ("[7:0]", "its_value"), ("[1:0]", "r_edges"),
            ("", "r_run"), ("[2:0]", "empty_wait")]
UART_OUT = [("[1:0]", "state", "state"), ("[7:0]", "count", "count"),
            ("[2:0]", "bit", "bit_idx"), ("[7:0]", "shift", "shift")]

# Planted bugs: name, file, [(text to find once, new text)], the property that must notice
# it. The checks inside the FIFO are switched off here: the pin alone must show the bug.
BUGS = [
    ("ready ignores full", "uart_tx_fifo",
     [("ready = !full && !sys_rst", "ready = !sys_rst")], "room_for_all"),
    ("ready is high in reset", "uart_tx_fifo",
     [("ready = !full && !sys_rst", "ready = !full")], "ready_low_in_reset"),
    ("FIFO is read while the transmitter is busy", "uart_tx_fifo",
     [(".rinc(tx_ready)", ".rinc(1'b1)")], "room_for_all"),
    ("transmitter does not look at empty", "uart_tx_fifo",
     [(".valid(!empty)", ".valid(1'b1)")], "nothing_extra"),
    ("transmitter waits while the FIFO is full", "uart_tx_fifo",
     [(".valid(!empty)", ".valid(!empty && !full)"), (".rinc(tx_ready)", ".rinc(tx_ready && !full)")],
     "line_not_stuck"),
    ("two data bits swapped", "uart_tx_fifo",
     [(".data(head)", ".data({head[7:2], head[0], head[1]})")], "right_byte"),
    ("no stop bit", "uart_tx", [("state <= S_STOP;", "state <= S_IDLE;")], "stop_bit_high"),
    ("line glitches in a data bit", "uart_tx",
     [("tx      <= shift[bit_idx + 3'd1];", "tx      <= shift[bit_idx];")], "right_byte"),
    ("start bit one sample short", "uart_tx",
     [("== CLKS_PER_BIT - 1) begin\n                        count   <= {CW{1'b0}};\n                        bit_idx",
       "== CLKS_PER_BIT - 2) begin\n                        count   <= {CW{1'b0}};\n                        bit_idx")],
     "start_bit_low"),
    ("data bits one sample short", "uart_tx",
     [("== CLKS_PER_BIT - 1) begin\n                        count <= {CW{1'b0}};\n                        if (bit_idx",
       "== CLKS_PER_BIT - 2) begin\n                        count <= {CW{1'b0}};\n                        if (bit_idx")],
     "data_bit_steady"),
    ("write address stuck at 0", "async_fifo",
     [("mem[wbin[AW-1:0]]", "mem[0]")], "right_byte"),
]

# An assumption that is too strong: the sender stops after two bytes. The proof still
# passes, because fewer cases are looked at. Only the covers show that something is wrong.
TOO_STRONG = "    always @* assume (!(valid && taken >= 2));\n"
# It must not forbid everything: the two bytes themselves can still be taken. If FREE_SENDER
# stopped working, the two assumptions would contradict each other and this would be lost too.
STILL_REACHED = "two_bytes_taken"
STILL_COVER = f"    always @(posedge gclk) {STILL_REACHED}: cover (taken == 2);\n"


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def build(name, aw, cpb, defines=(), bug_in=None, edits=(), extra="",
          fifo_checks=True):
    """Put the properties into copies of the three modules and compile them to .smt2."""
    os.makedirs(WORK, exist_ok=True)
    rtl = {m: read("rtl", m + ".v") for m in ("async_fifo", "uart_tx", "uart_tx_fifo")}
    for find, new in edits:
        rtl[bug_in] = replace_once(rtl[bug_in], find, new)

    fifo = rtl["async_fifo"]
    for side in ("wgray", "rgray"):          # the crossing goes through the wire model
        fifo = replace_once(fifo, f"{side}_cross = {side};",
                            f"{side}_wire, {side}_cross = {side}_wire;")
    ports = "".join(f",\n    output wire {w} f_{n}" for w, n in FIFO_OUT)
    fifo = replace_once(fifo, "output reg              rempty", "output reg              rempty" + ports)
    outs = "".join(f"    assign f_{n} = {n};\n" for _, n in FIFO_OUT)
    props = read("formal", "async_fifo_props.vh")
    if not fifo_checks:                      # keep the clock and wire model, switch the checks off
        props = re.sub(r"\bassert \(", "assert (1'b1 || ", props)
    fifo = replace_once(fifo, "endmodule", props + outs + "endmodule")

    uart = rtl["uart_tx"]
    ports = "".join(f",\n    output wire {w} u_{n}" for w, n, _ in UART_OUT)
    uart = replace_once(uart, "output reg        tx", "output reg        tx" + ports)
    outs = "".join(f"    assign u_{n} = {source};\n" for _, n, source in UART_OUT)
    uart = replace_once(uart, "endmodule", outs + "endmodule")

    top = rtl["uart_tx_fifo"]
    wires = "".join(f"    wire {w} f_{n};\n" for w, n in FIFO_OUT)
    wires += "".join(f"    wire {w} u_{n};\n" for w, n, _ in UART_OUT)
    top = replace_once(top, "    wire       full;", wires + "    wire       full;")
    top = replace_once(top, ".rempty(empty)", ".rempty(empty)" + "".join(f", .f_{n}(f_{n})" for _, n in FIFO_OUT))
    top = replace_once(top, ".tx(tx)", ".tx(tx)" + "".join(f", .u_{n}(u_{n})" for _, n, _ in UART_OUT))
    top = replace_once(top, "endmodule", "    wire f_empty = empty;\n"
                       + read("formal", "uart_tx_fifo_props.vh") + extra + "endmodule")

    path = os.path.join(WORK, "top_" + name)
    with open(path + ".v", "w") as f:
        f.write(fifo + uart + top)
    flags = " ".join("-D" + d for d in defines)
    script = (f"read_verilog -formal {flags} {path}.v; "
              f"chparam -set AW {aw} -set CLKS_PER_BIT {cpb} uart_tx_fifo; "
              "prep -flatten -top uart_tx_fifo; memory_nordff; clk2fflogic; opt -full; "
              f"write_smt2 -wires {path}.smt2")
    done = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"uart_fifo_formal: yosys failed on {name}\n{done.stdout}{done.stderr}")
    return path


def failed(out):
    """The lines of the solver that name a broken property."""
    return [line for line in out.splitlines() if "Assert failed" in line]


def names(lines):
    found = []
    for line in lines:
        name = line.split(": ")[-1].split(" (")[0].split(".")[-1]
        if name not in found:
            found.append(name)
    return found


def prove(name, aw, cpb, extra=""):
    path = build(name, aw, cpb, ["HELPERS"], extra=extra)
    base, _, out1, t1 = solve(path, BASE_STEPS)
    step, _, out2, t2 = solve(path, K, ["-i"])
    return base, step, t1 + t2, names(failed(out1) + failed(out2))


def cover(name, steps, defines=(), extra=""):
    path = build(name, 2, 2, ["SCHEDULE", "IDEAL_WIRES", *defines], extra=extra)
    _, _, out, seconds = solve(path, steps, ["-c"])
    found = {}
    for line in out.splitlines():
        if "Reached cover" in line:
            for c in [*COVERS, STILL_REACHED]:
                if re.search(rf"\b{c}\b", line):
                    found[c] = int(re.search(r"in step (\d+)", line).group(1))
    return found, seconds


def check_proof():
    ok = True
    for aw, cpb in SIZES:
        base, step, seconds, why = prove(f"proof_{aw}_{cpb}", aw, cpb)
        ok &= base and step
        print(f"induction  FIFO depth {1 << aw:2}, {cpb:2} clocks per bit: base case {BASE_STEPS} steps "
              f"{'passes' if base else 'FAILS'}, induction step (k = {K}) {'passes' if step else 'FAILS'} "
              f"({seconds:.0f} s)" + (": holds for any number of steps" if base and step else f" {why}"))
    return ok


def check_covers():
    found, seconds = cover("covers", COVER_STEPS)
    for c in COVERS:
        print(f"cover      {c:20} " + (f"reached at step {found[c]}" if c in found else "NOT REACHED"))
    print(f"           ({seconds:.0f} s, FIFO depth 4, 2 clocks per bit)")
    ok = len(found) == len(COVERS)

    # Self-test: the only difference between the two cover runs is the assumption
    print(f"\nSelf-test, {SHORT_STEPS} steps, sender free: add an assumption that is too strong "
          "(the sender stops after two bytes)")
    base, step, _, why = prove("strong_proof", 2, 2, TOO_STRONG)
    print(f"induction  with it: {'still passes' if base and step else 'FAILS ' + str(why)}")
    ok &= base and step
    without, _ = cover("free_covers", SHORT_STEPS, ["FREE_SENDER"], STILL_COVER)
    with_it, _ = cover("strong_covers", SHORT_STEPS, ["FREE_SENDER"], TOO_STRONG + STILL_COVER)
    for c in [*FULL_COVERS, STILL_REACHED]:
        good = c in without and (c in with_it) == (c == STILL_REACHED)
        ok &= good
        print(f"cover      {c:20} without it: {'reached' if c in without else 'NOT REACHED':12} "
              f"with it: {'reached' if c in with_it else 'not reached'}{'' if good else '  UNEXPECTED'}")
    return ok


def check_bugs():
    ok = True
    path = build("bug_none", 2, 2, ["SCHEDULE", "IDEAL_WIRES"], fifo_checks=False)
    passed, _, out, seconds = solve(path, BUG_STEPS)
    ok &= passed
    print(f"{'unchanged design':44} {'nothing found' if passed else 'BROKEN ' + str(names(failed(out)))} "
          f"in {BUG_STEPS} steps ({seconds:.0f} s)")
    for i, (name, module, edits, want) in enumerate(BUGS):
        offered = ["OFFERED=0"] if want == "nothing_extra" else []      # the sender is silent
        path = build(f"bug_{i}", 2, 2, ["SCHEDULE", "IDEAL_WIRES", *offered], module, edits, fifo_checks=False)
        passed, step, out, seconds = solve(path, BUG_STEPS)
        got = names(failed(out))
        good = not passed and want in got
        ok &= good
        print(f"{name:44} {'nothing found' if passed else '+'.join(got) + f' at step {step}'} "
              f"({seconds:.0f} s){'' if good else '  UNEXPECTED, wanted ' + want}")
    return ok


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    commands = {"proof": check_proof, "covers": check_covers, "bugs": check_bugs}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    good = commands[sys.argv[1]]()
    print(f"uart_fifo_formal: {sys.argv[1]} {'ok' if good else 'FAILED'}")
    sys.exit(0 if good else 1)
