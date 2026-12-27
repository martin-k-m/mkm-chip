#!/usr/bin/env python3
"""What does the generated APB testbench really exercise? Needs Icarus Verilog only.

A small monitor prints every clock of the simulation. Python reads that and ticks bins.
The list of bins comes from the register map, before the simulation runs.

  python3 scripts/coverage.py               timer and gpio. Fails if a bin is empty or the testbench fails
  python3 scripts/coverage.py --fuzz 25     and 25 random maps, and 25 with awkward names
  python3 scripts/coverage.py --selftest    plant bugs: bins must become empty
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from regforge import __main__ as cli, regmap, tb  # noqa: E402
from regforge.formal import spread  # noqa: E402

BUS = ("rst_n", "psel", "penable", "pwrite", "paddr", "pwdata", "pstrb", "prdata", "pslverr")


def monitor(block):
    """A second top module. It only looks. At the rising edge it sees the values before that edge."""
    bench = f"tb_{block.name}_apb"

    def seen_in_tb(word):  # the ports in the word, with the path of the testbench in front
        return "{" + ", ".join(p if "'" in p else f"{bench}.{p}" for p in word[1:-1].split(", ")) + "}"
    values = [f"{bench}.{n}" for n in BUS]
    for r in block.registers:
        values += [seen_in_tb(spread(r, ["rw", "w1c"], "o")), seen_in_tb(spread(r, ["w1c"], "set_i")),
                   seen_in_tb(spread(r, ["ro"], "i"))]
    show = " ".join(["%h"] * len(values))
    return (f"module monitor;\n  always @(posedge {bench}.clk)\n"
            f"    $display(\"CLOCK {show}\", {', '.join(values)});\nendmodule\n")


def number(text):
    try:
        return int(text, 16)
    except ValueError:
        return None  # x or z: only before the first reset


def simulate(block, files):
    """(does the testbench pass, [one dictionary per rising clock edge])"""
    with tempfile.TemporaryDirectory() as folder:
        cli.write({**files, "monitor.sv": monitor(block)}, folder)
        subprocess.run(["iverilog", "-g2012", "-s", f"tb_{block.name}_apb", "-s", "monitor", "-o", "sim.vvp",
                        "-f", "sim.f", "monitor.sv"], cwd=folder, check=True)
        run = subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True)
    lines, clocks = run.stdout.splitlines(), []
    for line in lines:
        if line.startswith("CLOCK "):
            values = [number(v) for v in line.split()[1:]]
            clock = dict(zip(BUS, values))
            rest = values[len(BUS):]
            for i, r in enumerate(block.registers):
                clock[r.offset] = dict(zip(("now", "sets", "ro"), rest[3 * i:3 * i + 3]))
            clocks.append(clock)
    passed = run.returncode == 0 and any(line.startswith("PASS: ") for line in lines)
    return passed, clocks


def bits(mask):
    return [b for b in range(32) if mask >> b & 1]


def make_bins(block):
    """{group: set of names}. Every name is something the testbench should do at least once."""
    regs, bins = block.registers, {}

    def add(group, names):
        bins.setdefault(group, set()).update(names)
    for r in regs:
        n = r.name
        add("register", {f"read {n}", f"write {n}"})
        add("strobes", {f"write {n} PSTRB={s:04b}" for s in range(16)})
        add("read value", {f"read {n}[{b}]={v}" for b in bits(r.mask("rw", "ro", "w1c")) for v in (0, 1)})
        add("rw bit", {f"{what} {n}[{b}]" for b in bits(r.mask("rw"))
                       for what in ("write 1 over 0 in", "write 0 over 1 in", "strobe off, other value for")})
        add("ro bit", {f"write the opposite of {n}[{b}]" for b in bits(r.mask("ro"))})
        add("w1c bit", {f"{what} {n}[{b}]" for b in bits(r.mask("w1c")) for what in (
            "event sets", "write 1 clears", "write 0 keeps", "strobe off keeps",
            "event and clear in one clock on", "event during a read of")})
        add("reset", {f"reset changes {n}[{b}]" for b in bits(r.mask("rw", "w1c"))})
    add("order", {f"{a} {x.name} then {b} {y.name}" for x in regs for y in regs
                  for a in ("read", "write") for b in ("read", "write")})
    add("select", {"idle clock", "PENABLE high for another slave"} | {f"another slave at the address of {r.name}" for r in regs})
    for op in ("read", "write"):
        add("error", {f"{op} {r.name} address + {k}" for r in regs for k in (1, 2, 3)})
        if 4 * len(regs) < 1 << block.addr_width:  # else every word has a register
            words = tb.unused_words(block)  # [] in a large address space: then any one of them will do
            add("error", {f"{op} unused word 0x{a:x}" for a in words} or {f"{op} an unused word"})
    return bins


def cover(block, files):
    """({group: names}, {(group, name) that happened}, transfers, does the testbench pass)"""
    bins, hit, regs = make_bins(block), set(), {r.offset: r for r in block.registers}
    listed = tb.unused_words(block)

    def tick(group, name):
        assert name in bins[group], f"unknown bin: {group}: {name}"
        hit.add((group, name))
    last, transfers, before = None, 0, None
    passed, clocks = simulate(block, files)
    for c in clocks:
        if c["rst_n"] != 1:
            # The flip-flops hold their reset values already, so work out what they held just before.
            for r in block.registers:
                for b in bits(r.mask("rw", "w1c") & (after(r, before) ^ r.reset) if before else 0):
                    tick("reset", f"reset changes {r.name}[{b}]")
            last = before = None
            continue
        before = c
        done = c["psel"] and c["penable"]
        addr, op = c["paddr"], "write" if c["pwrite"] else "read"
        lanes = lane_mask(c)
        for r in block.registers:
            state, writing = c[r.offset], done and c["pwrite"] and addr == r.offset
            for b in bits(r.mask("w1c")):
                old, event = state["now"] >> b & 1, state["sets"] >> b & 1
                one, lane = c["pwdata"] >> b & 1, lanes >> b & 1
                name = f"{r.name}[{b}]"
                if event and not old:
                    tick("w1c bit", f"event sets {name}")
                if event and writing and one and lane:
                    tick("w1c bit", f"event and clear in one clock on {name}")
                if event and not old and done and not c["pwrite"] and addr == r.offset:
                    tick("w1c bit", f"event during a read of {name}")
                if writing and old and not event and (one or lane):  # 0 with the strobe off tests nothing
                    what = "write 0 keeps" if not one else "write 1 clears" if lane else "strobe off keeps"
                    tick("w1c bit", f"{what} {name}")
        if not c["psel"]:
            if c["penable"]:
                tick("select", "PENABLE high for another slave")
                if addr in regs:
                    tick("select", f"another slave at the address of {regs[addr].name}")
            else:
                tick("select", "idle clock")
            last = None
        if not done:
            continue
        transfers += 1
        if addr not in regs:
            near = regs.get(addr & ~3)
            if addr % 4 and near:
                tick("error", f"{op} {near.name} address + {addr % 4}")
            elif addr % 4 == 0:
                tick("error", f"{op} unused word 0x{addr:x}" if listed else f"{op} an unused word")
            last = None
            continue
        r = regs[addr]
        tick("register", f"{op} {r.name}")
        if last:
            tick("order", f"{last} then {op} {r.name}")
        last = f"{op} {r.name}"
        if op == "read":
            for b in bits(r.mask("rw", "ro", "w1c")):
                tick("read value", f"read {r.name}[{b}]={c['prdata'] >> b & 1}")
            continue
        tick("strobes", f"write {r.name} PSTRB={c['pstrb']:04b}")
        for b in bits(r.mask("rw")):
            old, new = c[addr]["now"] >> b & 1, c["pwdata"] >> b & 1
            if old != new:
                on = lanes >> b & 1
                tick("rw bit", (f"write {new} over {old} in " if on else "strobe off, other value for ") + f"{r.name}[{b}]")
        for b in bits(r.mask("ro")):
            if lanes >> b & 1 and c["pwdata"] >> b & 1 != c[addr]["ro"] >> b & 1:
                tick("ro bit", f"write the opposite of {r.name}[{b}]")
    return bins, hit, transfers, passed


def lane_mask(c):
    return sum(0xFF << 8 * i for i in range(4) if c["pstrb"] >> i & 1)


def after(r, c):
    """What r holds after this clock, worked out from the pins in it."""
    now, data = c[r.offset]["now"], c["pwdata"] & lane_mask(c)
    if c["psel"] and c["penable"] and c["pwrite"] and c["paddr"] == r.offset:
        rw = r.mask("rw")
        now = (now & ~(lane_mask(c) & rw) | data & rw) & ~(data & r.mask("w1c"))
    return now | c[r.offset]["sets"]


def report(title, block, files):
    """Print the table. Returns (the empty bins, does the testbench pass)."""
    bins, hit, transfers, passed = cover(block, files)
    empty = sorted((g, n) for g, names in bins.items() for n in names if (g, n) not in hit)
    total = sum(map(len, bins.values()))
    print(f"{title}: {total - len(empty)} of {total} bins hit in {transfers} transfers")
    if not passed:
        print("  THE TESTBENCH FAILS on this block, so full bins do not count")
    for group, names in bins.items():
        left = [n for g, n in empty if g == group]
        print(f"  {group:<11} {len(names) - len(left):>4} of {len(names)}")
        for name in left[:10]:
            print(f"      never: {name}")
        if len(left) > 10:
            print(f"      and {len(left) - 10} more")
    return empty, passed


def without(files, bench, step):
    """The testbench with one numbered step cut out."""
    text = files[bench]
    start, end = text.index(f"    // {step}. "), text.find(f"    // {step + 1}. ")
    end = end if end > 0 else text.index("    if (errors != 0)")
    return {**files, bench: text[:start] + text[end:]}


def selftest():
    """Bins must become empty when the block is broken, and when the testbench does less."""
    block = regmap.load(ROOT / "maps/timer.toml")
    files, design, bench = cli.outputs(block, bus="apb"), "rtl/timer_regs.sv", "tb/tb_timer_apb.sv"

    def broken(good, bad):
        assert files[design].count(good) == 1, good
        return {**files, design: files[design].replace(good, bad)}
    good = True
    trials = [("planted bug: event input not connected", broken("| status_done_set_i;", "| 1'b0;"), "read status[0]=1"),
              ("planted bug: load bit 7 stuck at 0", broken("bus_rdata[31:0] = load_value_o;",
               "bus_rdata[31:0] = load_value_o & 32'hffffff7f;"), "read load[7]=1")]
    trials += [(f"testbench without step {step}", without(files, bench, step), name) for step, name in (
        (8, "reset changes ctrl[0]"),
        (10, "write load PSTRB=1101"))]
    for title, changed, name in trials:
        empty = [n for _, n in report(title, block, changed)[0]]
        good &= name in empty
        print(f"{'caught' if name in empty else 'MISSED'}  expected to be empty: {name}\n")
    # Step 10 fills a hole that hid a real kind of bug: decode of an address nobody tried.
    alias = broken("hit_ctrl = (bus_addr == 8'h00);", "hit_ctrl = (bus_addr == 8'h00) || (bus_addr == 8'h9c);")
    for title, changed, want in (("without step 10", without(alias, bench, 10), "PASS"), ("complete", alias, "FAIL")):
        said = "PASS" if simulate(block, changed)[0] else "FAIL"
        good &= said == want
        print(f"unused address 0x9c also writes ctrl, testbench {title}: {said}")
    return 0 if good else 1


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("maps", nargs="*", default=[ROOT / "maps/timer.toml", ROOT / "maps/gpio.toml"])
    args.add_argument("--fuzz", type=int, default=0, metavar="N")
    args.add_argument("--selftest", action="store_true")
    opts = args.parse_args()
    if opts.selftest:
        return selftest()
    blocks = [(Path(path).stem, regmap.load(path)) for path in opts.maps]
    if opts.fuzz:
        from fuzz import maps
        blocks += maps(opts.fuzz)
    results = [report(name, block, cli.outputs(block, bus="apb")) for name, block in blocks]
    return 0 if all(passed and not empty for empty, passed in results) else 1


if __name__ == "__main__":
    sys.exit(main())
