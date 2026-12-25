#!/usr/bin/env python3
"""The register block can_regs against a bare can_node (tb/tb_regs.v), and planted bugs.

  regs.py          the test
  regs.py mutants  one bug at a time in rtl/can_regs.v. The test must notice each one
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
NODE = [f"rtl/{name}.v" for name in ("can_crc15", "can_btl", "can_txser", "can_bsp", "can_fce", "can_node")]
REGS = "rtl/can_regs.v"

BUGS = [
    ("the pin is dominant while the node is off", "assign can_tx = node_tx | ~enable;", "assign can_tx = node_tx & enable;"),
    ("the pin floats before the first clock", "enable = 1'b0;   ", "enable;   "),
    ("the timing changes while the node is on", "if (!enable) {sjw", "if (1) {sjw"),
    ("the data words are swapped", "if (addr == 3'd1) tx_data[31:0]  <= wdata;", "if (addr == 3'd1) tx_data[63:32] <= wdata; if (addr == 3'd2) tx_data[31:0] <= wdata; if (0)"),
    ("remote and extended are swapped, sending", ".tx_ext(tx_id[31]),\n        .tx_rtr(tx_id[30])", ".tx_ext(tx_id[30]),\n        .tx_rtr(tx_id[31])"),
    ("remote and extended are swapped, receiving", "{rx_ext, rx_rtr, 1'b0, rx_id}", "{rx_rtr, rx_ext, 1'b0, rx_id}"),
    ("a closed mailbox can be written", "end else if (waiting) begin\n            if (node_ready) waiting <= 1'b0;\n        end else if (write) begin",
     "end else if (waiting & node_ready) begin\n            waiting <= 1'b0;\n        end else if (write) begin"),
    ("idle while a frame is in the node", "node_ready & ~waiting, ~waiting}", "~waiting, ~waiting}"),
    ("the mailbox is free while it waits", "node_ready & ~waiting, ~waiting}", "node_ready & ~waiting, 1'b1}"),
    ("next also moves an empty buffer", "wdata[0] & any)", "wdata[0])"),
    ("a frame shows before it is copied", "wire              any  = (head != tail);", "wire              any  = (head != tail) | copying;"),
    ("a full buffer takes one more", "if (full) lost <= 1'b1;\n                else copying", "if (full) lost <= 1'b1;\n                copying"),
    ("a lost frame is not reported", "if (full) lost <= 1'b1;", "if (full) lost <= 1'b0;"),
    ("full is one frame early", "wire              full = (head == {~tail[FIFO_BITS], tail[FIFO_BITS-1:0]});",
     "wire [FIFO_BITS:0] used = head - tail; wire full = used >= (1 << FIFO_BITS) - 1;"),
    ("lost cannot be cleared", "if (command & wdata[1]) lost <= 1'b0;", ""),
    ("any command clears the error", "if (command & wdata[2])", "if (command)"),
    ("the error is never cleared", "if (command & wdata[2]) last_error <= 3'd0;", ""),
    ("a bit error reads as none", "last_error <= code + 3'd1", "last_error <= code"),
    ("errors of the sender are not kept", "if (rx_err | tx_err)", "if (rx_err)"),
    ("bus-off ends by itself", ".recover(command & wdata[3])", ".recover(1'b1)"),
    ("recover does nothing", ".recover(command & wdata[3])", ".recover(1'b0)"),
    ("switching off keeps the received frames", "if (off) begin\n            {head, tail, step} <= 0;", "if (rst) begin\n            {head, tail, step} <= 0;"),
    ("the copy stops one word early", "if (step == 2'd3) begin", "if (step == 2'd2) begin"),
    ("the two counters are swapped", "{5'd0, last_error, rec, 7'd0, tec}", "{5'd0, last_error, tec[7:0], 8'd0, rec}"),
]


def simulate(regs, name):
    """Returns the number of checks, and the lines that say BAD."""
    exe = os.path.join(BUILD, name)
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", "-s", "tb_regs", "-o", exe, regs, *NODE, "tb/tb_regs.v"],
                   cwd=ROOT, check=True)
    log = subprocess.run(["vvp", "-n", exe], capture_output=True, text=True, check=True).stdout
    done = re.search(r"^DONE (\d+) checks", log, re.M)
    bad = re.findall(r"^BAD.*", log, re.M)
    return int(done[1]) if done else 0, bad or ([] if done else ["BAD: no end"])


def mutants():
    with open(os.path.join(ROOT, REGS)) as f:
        good = f.read()
    missed = 0
    for n, (name, old, new) in enumerate(BUGS):
        if good.count(old) != 1:
            sys.exit(f"{name}: the text to change must be there once")
        path = os.path.join(BUILD, f"regs_bug{n}.v")
        with open(path, "w") as f:
            f.write(good.replace(old, new))
        bad = simulate(path, f"regs_bug{n}")[1]
        missed += not bad
        print(f"{name:45}{'caught: ' + bad[0][4:90] if bad else 'MISSED'}")
    print(f"regs: {len(BUGS) - missed} of {len(BUGS)} planted bugs caught")
    return missed


def main():
    os.makedirs(BUILD, exist_ok=True)
    if sys.argv[1:] == ["mutants"]:
        sys.exit(bool(mutants()))
    checks, bad = simulate(REGS, "regs")
    print("\n".join(bad[:20]) or f"regs: {checks} checks, all good")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
