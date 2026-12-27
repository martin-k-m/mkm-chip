#!/usr/bin/env python3
"""Which cases do the FIFO testbenches really reach? Needs iverilog 12 or newer.

tb/fifo_cover.v counts the cases ("bins") while a testbench runs. A bin with 0 hits is a
hole: the testbench passes, but it says nothing about that case.

Usage: python3 tools/fifo_coverage.py            table of the bins, fails if the holes changed
       python3 tools/fifo_coverage.py selftest   weaker testbenches must show new holes
       python3 tools/fifo_coverage.py bugs       bugs that only the second testbench notices
"""
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIFO_RTL = ["rtl/async_fifo.v"]
TOP_RTL = FIFO_RTL + ["rtl/uart_tx_fifo.v", "rtl/uart_tx.v", "rtl/uart_rx.v"]

# column: (testbench, address width, parameters, plusargs)
RUNS = {
    "fifo-4": ("tb_async_fifo", 2, {}, []),
    "fifo-4-wire": ("tb_async_fifo", 2, {}, ["+SKEW"]),
    "fifo-16": ("tb_async_fifo", 4, {}, []),
    "fifo-16-wire": ("tb_async_fifo", 4, {}, ["+SKEW"]),
    "top": ("tb_uart_tx_fifo", 4, {}, []),
    "top-random-4": ("tb_uart_tx_fifo_random", 2, {}, []),
    "top-random-16": ("tb_uart_tx_fifo_random", 4, {"CPB": 8}, []),
}
BEFORE = ["fifo-4", "fifo-4-wire", "fifo-16", "fifo-16-wire", "top"]
RANDOM = ["top-random-4", "top-random-16"]

# Bins that no run reaches, with the reason. Checked: a new hole or a closed one is an error.
KNOWN_HOLES = {
    (4, "all_256_byte_values"): "the run with all 256 values has depth 16",
    (4, "read_pointer_seen_moving_by_DEPTH"): "see depth 16",
    (16, "read_pointer_seen_moving_by_DEPTH"):
        "needs a reader that stops, then empties a full FIFO in one write clock",
}


def simulate(name, edits=(), cover=True):
    """Run one column. Returns (passed, {bin: hits}). An edit is (file, text, new text)."""
    bench, aw, params, plusargs = RUNS[name]
    top = bench != "tb_async_fifo"
    files = (TOP_RTL if top else FIFO_RTL) + [f"tb/{bench}.v"] + (["tb/fifo_cover.v"] if cover else [])
    with tempfile.TemporaryDirectory(prefix="fifo-cov.") as work:
        paths = []
        for file in files:
            path = os.path.join(ROOT, file)
            changes = [(find, new) for where, find, new in edits if where == file]
            if changes:
                with open(path) as f:
                    text = f.read()
                for find, new in changes:
                    if text.count(find) != 1:
                        sys.exit(f"fifo_coverage: found {text.count(find)} times in {file}: {find}")
                    text = text.replace(find, new)
                path = os.path.join(work, os.path.basename(file))
                with open(path, "w") as f:
                    f.write(text)
            paths.append(path)
        dut = f"{bench}.dut"
        command = ["iverilog", "-g2012", "-o", work + "/sim", "-s", bench]
        if bench != "tb_uart_tx_fifo":                 # that one has a fixed depth of 16
            command.append(f"-P{bench}.AW={aw}")
        command += [f"-P{bench}.{key}={value}" for key, value in params.items()]
        if cover:
            command += ["-s", "fifo_cover", f"-DAW={aw}", f"-DFIFO={dut}{'.fifo' if top else ''}"]
            if top:
                command += [f"-DTX={dut}.tx_i", f"-DTOP={dut}"]
        done = subprocess.run(command + paths, capture_output=True, text=True)
        if done.returncode != 0:
            sys.exit(f"fifo_coverage: {name} does not compile\n{done.stderr}")
        out = subprocess.run(["vvp", "-n", work + "/sim", *plusargs], capture_output=True,
                             text=True, timeout=900).stdout
    if "ALL PASSED" not in out and "FAIL" not in out:
        sys.exit(f"fifo_coverage: {name} gave no verdict\n{out[-500:]}")
    bins = {m[1]: int(m[2]) for m in re.finditer(r"^cov (\w+) (\d+)$", out, re.M)}
    if cover and not bins:
        sys.exit(f"fifo_coverage: {name} counted nothing")
    return "ALL PASSED" in out, bins


def group(name):
    """write_at_pointer_3 -> write_at_pointer_N, so that a row stands for a family of bins."""
    return re.sub(r"_\d+(?=_|$)", "_N", name) if not name.startswith("all_256") else name


def holes(columns):
    """Bins that are 0 in every one of these runs, per depth: {(depth, bin)}"""
    hit, seen = set(), set()
    for name, bins in columns.items():
        depth = 1 << RUNS[name][1]
        for b, hits in bins.items():
            seen.add((depth, b))
            if hits:
                hit.add((depth, b))
    return seen - hit


def show(columns):
    rows = []
    for bins in columns.values():
        rows += [g for g in dict.fromkeys(map(group, bins)) if g not in rows]
    print(f"{'bins reached / bins':44}" + "".join(f"{name:>15}" for name in columns))
    for row in rows:
        cells = []
        for bins in columns.values():
            mine = [hits for b, hits in bins.items() if group(b) == row]
            cells.append("-" if not mine else f"{sum(h > 0 for h in mine)}/{len(mine)}"
                         + ("" if all(mine) else " !"))
        print(f"{row:44}" + "".join(f"{c:>15}" for c in cells))


def table():
    results = {name: simulate(name) for name in RUNS}
    ok = all(passed for passed, _ in results.values())
    columns = {name: bins for name, (_, bins) in results.items()}
    show(columns)
    print('"!" marks a hole in that run, "-" means the bin does not exist there')
    before = holes({n: columns[n] for n in BEFORE})
    after = holes(columns)
    print(f"\nHoles in all runs of the older testbenches together: {len(before)}")
    for depth, b in sorted(before):
        print(f"  depth {depth:2}  {b:44} {'STILL OPEN' if (depth, b) in after else 'closed by the random testbench'}")
    print(f"Holes that are left: {len(after)}")
    for hole in sorted(after):
        print(f"  depth {hole[0]:2}  {hole[1]:44} {KNOWN_HOLES.get(hole, 'NOT EXPLAINED')}")
    for hole in sorted(set(KNOWN_HOLES) - after):
        print(f"  depth {hole[0]:2}  {hole[1]} is reached now: remove it from KNOWN_HOLES")
    return ok and after == set(KNOWN_HOLES)


# A testbench made weaker on purpose. The test still passes, only the coverage shows it.
# (The first one has its own check that full was reached. That check is deleted here too.)
WEAKER = [
    ("reads never stop, slow writer", "fifo-4",
     [("tb/tb_async_fifo.v", "if (t == 0) begin whalf = 1000;  rhalf = 20000;", "begin whalf = 20000; rhalf = 1000; rpct = 100;"),
      ("tb/tb_async_fifo.v", "if (t == 2) begin whalf = 5000;  rhalf = 5001;", "if (t == 2) begin whalf = 20000; rhalf = 1000;"),
      ("tb/tb_async_fifo.v", 'if (refused_full == 0)  fail("the test never reached full");', "")],
     ["full_rises", "write_refused_when_full", "write_with_3_inside"]),
    ("no reset in the middle of the traffic", "top-random-4",
     [("tb/tb_uart_tx_fifo_random.v", "if (t % 3 == 2) begin", "if (0) begin")],
     ["reset_with_words_inside", "reset_in_data_bits"]),
]


def selftest():
    ok = True
    for what, run, edits, lost in WEAKER:
        passed, bins = simulate(run, edits=edits)
        _, normal = simulate(run)
        new = [b for b in lost if bins[b] == 0 and normal[b] > 0]
        good = passed and new == lost
        ok &= good
        print(f"{what}: the testbench {'still passes' if passed else 'fails'}, new holes: "
              f"{', '.join(new) or 'none'}{'' if good else '  UNEXPECTED'}")
    return ok


# (bug, edits, does the older top testbench notice it, does the random one)
BUGS = [
    ("unchanged design", [], False, False),
    ("ready is high in reset",
     [("rtl/uart_tx_fifo.v", "ready = !full && !sys_rst", "ready = !full")], False, True),
    ("reset does not stop a frame",
     [("rtl/uart_tx.v", "    reg [1:0]  state;", "    reg [1:0]  state = S_IDLE;"),
      ("rtl/uart_tx.v", "        if (rst) begin\n            state   <= S_IDLE;", "        if (rst) begin")],
     False, True),
    ("ready ignores full",
     [("rtl/uart_tx_fifo.v", "ready = !full && !sys_rst", "ready = !sys_rst")], True, True),
    ("ready has a second driver",
     [("rtl/uart_tx_fifo.v", "    assign ready = !full && !sys_rst;",
       "    assign ready = !full && !sys_rst;\n    assign ready = !sys_rst;")], True, True),
]


def bugs():
    ok = True
    for what, edits, want_old, want_new in BUGS:
        old = not simulate("top", edits=edits, cover=False)[0]
        new = not all(simulate(run, edits=edits, cover=False)[0] for run in RANDOM)
        good = (old, new) == (want_old, want_new)
        ok &= good
        print(f"{what:32} tb_uart_tx_fifo: {'caught' if old else 'passes':8} "
              f"random: {'caught' if new else 'passes'}{'' if good else '  UNEXPECTED'}")
    return ok


if __name__ == "__main__":
    commands = {"table": table, "selftest": selftest, "bugs": bugs}
    command = sys.argv[1] if len(sys.argv) == 2 else "table"
    if len(sys.argv) > 2 or command not in commands:
        sys.exit(__doc__)
    good = commands[command]()
    print(f"fifo_coverage: {command} {'ok' if good else 'FAILED'}")
    sys.exit(0 if good else 1)
