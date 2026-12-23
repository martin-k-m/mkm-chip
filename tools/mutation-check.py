#!/usr/bin/env python3
"""Mutation check: does the testbench notice when the RTL is wrong?

Each entry below is one deliberate bug (a text replacement in one file). The script
copies the repo to a scratch folder, plants the bug, runs `make sim` and reports
whether it failed (caught) or still passed (NOT CAUGHT). Bugs are chosen by hand, so
"all caught" says the testbench is sensitive to these mistakes and nothing more.

One entry is expected to be missed: removing the input synchronizer changes nothing
in a simulation, because simulation has no metastability. It is in the list on
purpose, to show what simulation cannot see.

Usage: python3 tools/mutation-check.py     (needs make and iverilog)
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (name, file, text to find (exactly once), replacement, expected_to_be_missed)
MUTANTS = [
    ("rx-reads-msb-first", "rtl/uart_rx.v", "shift[bit_idx] <= sync1;", "shift[7 - bit_idx] <= sync1;", False),
    ("rx-ignores-stop-bit", "rtl/uart_rx.v", "                        if (sync1) begin\n                            data  <= shift;", "                        if (1'b1) begin\n                            data  <= shift;", False),
    ("rx-no-glitch-filter", "rtl/uart_rx.v", "                        if (!sync1) begin\n                            count   <=", "                        if (1'b1) begin\n                            count   <=", False),
    ("rx-samples-at-end-of-bit", "rtl/uart_rx.v", "localparam integer HALF_WAIT = CLKS_PER_BIT / 2;", "localparam integer HALF_WAIT = CLKS_PER_BIT - 1;", False),
    ("rx-never-flags-framing-error", "rtl/uart_rx.v", "frame_err <= 1'b1;", "frame_err <= 1'b0;", False),
    ("rx-reads-seven-bits", "rtl/uart_rx.v", "                        if (bit_idx == 3'd7) begin\n                            state <= S_STOP;", "                        if (bit_idx == 3'd6) begin\n                            state <= S_STOP;", False),
    ("rx-not-reset-by-rst", "rtl/uart_rx.v", "        if (rst) begin\n            sync0", "        if (1'b0) begin\n            sync0", False),
    # caught only by the back-to-back sweep: with idle time after a frame a late stop sample still reads high
    ("rx-stop-sample-late-at-100", "rtl/uart_rx.v", "                S_STOP: begin\n                    if (count == CLKS_PER_BIT - 1) begin", "                S_STOP: begin\n                    if (count == CLKS_PER_BIT - 1 + (CLKS_PER_BIT >= 100 ? 12 : 0)) begin", False),
    ("tx-stop-bit-low", "rtl/uart_tx.v", "tx    <= 1'b1;    // stop bit", "tx    <= 1'b0;    // stop bit", False),
    ("tx-start-bit-high", "rtl/uart_tx.v", "tx      <= 1'b0;      // start bit begins now", "tx      <= 1'b1;      // start bit begins now", False),
    ("tx-always-ready", "rtl/uart_tx.v", "assign ready = (state == S_IDLE);", "assign ready = 1'b1;", False),
    ("tx-data-bits-too-long", "rtl/uart_tx.v", "                    if (count == CLKS_PER_BIT - 1) begin\n                        count <= {CW{1'b0}};\n                        if (bit_idx == 3'd7) begin", "                    if (count == CLKS_PER_BIT) begin\n                        count <= {CW{1'b0}};\n                        if (bit_idx == 3'd7) begin", False),
    ("rx-no-input-synchronizer (expected miss)", "rtl/uart_rx.v", "sync1     <= sync0;", "sync1     <= rx;", True),
]


def main():
    caught = missed = unexpected = 0
    work = tempfile.mkdtemp(prefix="rtl-uart-mut.")
    try:
        for name, path, find, repl, expect_miss in MUTANTS:
            tree = os.path.join(work, "tree")
            shutil.rmtree(tree, ignore_errors=True)
            shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "build"))
            full = os.path.join(tree, path)
            text = open(full).read()
            if text.count(find) != 1:
                print(f"MUTANT {name}: could not be applied (text found {text.count(find)} times)")
                unexpected += 1
                continue
            open(full, "w").write(text.replace(find, repl))
            r = subprocess.run(["make", "sim"], cwd=tree, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"MUTANT {name}: caught")
                caught += 1
                if expect_miss:
                    unexpected += 1
            else:
                print(f"MUTANT {name}: NOT CAUGHT" + (" (expected: simulation has no metastability)" if expect_miss else ""))
                missed += 1
                if not expect_miss:
                    unexpected += 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{caught} caught, {missed} not caught, {unexpected} unexpected")
    sys.exit(1 if unexpected else 0)


main()
