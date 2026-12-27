#!/usr/bin/env python3
"""Plant one bug at a time in the generated RTL. The testbench must fail every time."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import __main__ as cli, regmap  # noqa: E402

# (what is broken, correct text in the generated RTL, broken text)
BUGS = [
    ("wrong reset value", "ctrl_mode_o <= 3'h2;", "ctrl_mode_o <= 3'h0;"),
    ("byte strobes ignored",
     "{{8{bus_wstrb[3]}}, {8{bus_wstrb[2]}}, {8{bus_wstrb[1]}}, {8{bus_wstrb[0]}}}", "32'hffffffff"),
    ("reads also write", "bus_valid && bus_write;", "bus_valid;"),
    ("writes ignore bus_valid", "bus_valid && bus_write;", "bus_write;"),
    ("any write clears w1c", "(bus_wdata & wmask) : 32'h0", "wmask : 32'h0"),
    ("clear beats hardware set",
     "(status_done_o & ~clr_status[0]) | status_done_set_i;",
     "(status_done_o | status_done_set_i) & ~clr_status[0];"),
    ("partial address decode", "(bus_addr == 8'h00);", "(bus_addr[3:0] == 4'h0);"),
    ("no error on unmapped address", "bus_err = bus_valid && !", "bus_err = 1'b0 && !"),
    ("field read from wrong bits", "bus_rdata[3:1] = ctrl_mode_o;", "bus_rdata[4:2] = ctrl_mode_o;"),
    ("reset made synchronous", "@(posedge clk or negedge rst_n)", "@(posedge clk)"),
]

# Bugs in the APB bridge, rtl/timer_apb.sv.
APB_BUGS = [
    ("acts in SETUP, not ACCESS", "access = psel && penable;", "access = psel && !penable;"),
    ("PENABLE ignored", "access = psel && penable;", "access = psel;"),
    ("PSEL ignored", "access = psel && penable;", "access = penable;"),
    ("PWRITE ignored, reads write", ".bus_write(pwrite)", ".bus_write(1'b1)"),
    ("PSTRB ignored", ".bus_wstrb(pstrb)", ".bus_wstrb(4'hf)"),
    ("PSLVERR missing", "pslverr = bus_err;", "pslverr = 1'b0;"),
    ("PSLVERR high in SETUP", "pslverr = bus_err;", "pslverr = bus_err || (psel && !penable);"),
    ("PREADY stuck low", "pready = 1'b1;", "pready = 1'b0;"),
]

# The APB build reuses the register block, so its testbench must catch these there too.
SHARED = ("wrong reset value", "any write clears w1c", "clear beats hardware set",
          "partial address decode", "field read from wrong bits", "reset made synchronous")


def timing_bugs(block, rtl, bus):
    """Bugs in when things happen, as (name, whole broken register block).

    Each one hits a register that is not the first in the map: the testbench once read
    the registers in map order, one per clock, and late ones had caught up by then.
    """
    def pick(access):
        return next((r, f) for r in block.registers[1:] for f in r.fields_of(access))

    def change(*pairs, logic=()):
        text = rtl
        # New signals go above the registers: Icarus 13 wants them declared before they are used.
        registers = "  always_ff @(posedge clk or negedge rst_n) begin"
        for good, bad in [*pairs, (registers, "\n".join([*logic, "", registers]))]:
            assert text.count(good) == 1, f"text to break not found exactly once: {good}"
            text = text.replace(good, bad)
        return text

    def late(name, width, value):
        return (f"  logic [{width - 1}:0] {name};\n"
                f"  always_ff @(posedge clk or negedge rst_n)\n"
                f"    if (!rst_n) {name} <= 0; else {name} <= {value};")

    reg, f = pick("rw")
    out, sel, hit = f"{reg.name}_{f.name}_o", f.sel, f"hit_{reg.name}"
    update = f"({out} & ~wmask{sel}) | (bus_wdata{sel} & wmask{sel})"
    yield "a write lands one clock late", change(
        (f"if (bus_wr && {hit}) begin", "if (late) begin"),
        (update, update.replace("wmask", "late_mask").replace("bus_wdata", "late_data")),
        logic=[late("late", 1, f"bus_wr && {hit}"), late("late_mask", 32, "wmask"),
               late("late_data", 32, "bus_wdata")])
    # On APB a copy that is one clock old is always up to date again: SETUP takes a clock.
    copy = "older" if bus == "apb" else "old"
    yield "a read shows a write too late", change(
        (f"bus_rdata{sel} = {out};", f"bus_rdata{sel} = {copy};"),
        logic=[late("old", f.width, out), late("older", f.width, "old")])
    # Two clocks, because an APB write comes two clocks after the one before it.
    yield "a write right after a write is lost", change(
        (f"if (bus_wr && {hit})", f"if (bus_wr && {hit} && !busy)"),
        logic=[late("busy1", 1, "bus_wr"), late("busy2", 1, "busy1"), "  wire busy = busy1 || busy2;"])
    # On APB the clock just before a write is its own SETUP, so look one clock further back.
    before = "quiet2" if bus == "apb" else "quiet1"
    yield "a write after a quiet clock is lost", change(
        (f"if (bus_wr && {hit})", f"if (bus_wr && {hit} && !{before})"),
        logic=[late("quiet1", 1, "!(bus_valid || bus_write)"), late("quiet2", 1, "quiet1")])
    yield "asleep for two clocks after reset", change(
        (f"if (bus_wr && {hit})", f"if (bus_wr && {hit} && awake)"),
        logic=[late("awake1", 1, "1'b1"), late("awake", 1, "awake1")])

    yield "a read needs write strobes", change(
        (f"bus_rdata{sel} = {out};", f"bus_rdata{sel} = |bus_wstrb ? {out} : 0;"))

    reg, f = pick("ro")
    port = f"{reg.name}_{f.name}_i"
    yield "a ro input is read one clock late", change(
        (f"bus_rdata{f.sel} = {port};", f"bus_rdata{f.sel} = old;"), logic=[late("old", f.width, port)])

    reg, f = pick("w1c")
    out, event = f"{reg.name}_{f.name}_o", f"{reg.name}_{f.name}_set_i"
    yield "a read shows an event before it is stored", change(
        (f"bus_rdata{f.sel} = {out};", f"bus_rdata{f.sel} = {out} | {event};"))
    yield "an event is stored one clock late", change(
        (f"| {event};", "| old;"), logic=[late("old", f.width, event)])
    yield "a w1c clear lands one clock late", change(
        (f"~clr_{reg.name}{f.sel}", "~old"), logic=[late("old", f.width, f"clr_{reg.name}{f.sel}")])
    yield "events are lost while the bus is quiet", change(
        ("    end else begin", "    end else if (bus_valid || bus_write) begin"))
    ports, body = rtl.split("\n);\n")
    yield "an output shows an event before it is stored", (
        f"{ports}\n);\n  logic [{f.width - 1}:0] stored;\n  assign {out} = stored | {event};\n"
        + body.replace(out, "stored"))


def simulate(folder):
    """Compile must succeed: a bug that only breaks the syntax proves nothing."""
    subprocess.run(["iverilog", "-g2012", "-o", "sim.vvp", "-f", "sim.f"], cwd=folder, check=True)
    return subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True)


def planted(map_name, bus):
    """(block, its correct files, [(bug, file, whole broken file)]). scripts/formal.py uses it too."""
    block = regmap.load(ROOT / "maps" / f"{map_name}.toml")
    files = cli.outputs(block, bus=bus)
    design = f"rtl/{block.name}_regs.sv"
    bugs = [(name, design, text) for name, text in timing_bugs(block, files[design], bus)]
    if map_name == "timer":  # these texts are from the timer block
        texts = [(design, *bug) for bug in BUGS if bus == "simple" or bug[0] in SHARED]
        if bus == "apb":
            texts += [("rtl/timer_apb.sv", *bug) for bug in APB_BUGS]
        for file, name, good, bad in texts:
            assert files[file].count(good) == 1, f"{name}: text to break not found exactly once"
            bugs.append((name, file, files[file].replace(good, bad)))
    if bus == "apb":
        file = f"rtl/{block.name}_apb.sv"
        old = files[file].replace(".bus_rdata(prdata)", ".bus_rdata(now)").replace(
            "  wire bus_err;", "  wire bus_err;\n  logic [31:0] now;\n  always_ff @(posedge clk) prdata <= now;")
        bugs.append(("PRDATA is taken in SETUP", file, old))
    return block, files, bugs


def plant(map_name, bus):
    """Returns (bugs caught, bugs planted) for one map on one bus."""
    block, files, bugs = planted(map_name, bus)
    with tempfile.TemporaryDirectory() as folder:
        cli.write(files, folder)
        clean = simulate(folder)
        if clean.returncode != 0 or "PASS" not in clean.stdout:
            sys.exit(f"the correct {map_name} block fails on the {bus} bus:\n{clean.stdout}")
        count = 0
        for name, file, broken in bugs:
            cli.write({**files, file: broken}, folder)
            result = simulate(folder)
            caught = result.returncode != 0 and "FAIL" in result.stdout
            count += caught
            first = next((ln for ln in result.stdout.splitlines() if ln.startswith("FAIL")), "")
            print(f"{'caught' if caught else 'MISSED'}  {name:<44} {first}")
    print(f"{count} of {len(bugs)} planted bugs caught: {map_name}, {bus} bus\n")
    return count, len(bugs)


def main():
    results = [plant(name, bus) for name in ("timer", "gpio") for bus in ("simple", "apb")]
    caught, planted = (sum(column) for column in zip(*results))
    print(f"{caught} of {planted} planted bugs caught in all")
    return 0 if caught == planted else 1


if __name__ == "__main__":
    sys.exit(main())
