#!/usr/bin/env python3
"""Plant one bug at a time and record which checks catch it.

Fails if a bug goes unnoticed, or if some check never fires at all: a check that
has never failed has not been shown to work.
"""
import json
import sys

from checks import CHECKS
from sim import HERE, REGFORGE, regforge_cli, regmap, simulate

sys.path.insert(0, str(REGFORGE / "scripts"))
from mutants import timing_bugs  # noqa: E402  regforge's bugs in when things happen

REGS, BRIDGE = "rtl/timer_regs.sv", "rtl/timer_apb.sv"
WMASK = "{{8{bus_wstrb[3]}}, {8{bus_wstrb[2]}}, {8{bus_wstrb[1]}}, {8{bus_wstrb[0]}}}"
READY = "assign pready = 1'b1;"

# (what is broken, file, correct text in the generated RTL, broken text)
BUGS = [
    ("wrong reset value", REGS, "ctrl_mode_o <= 3'h2;", "ctrl_mode_o <= 3'h0;"),
    ("write strobes ignored", REGS, WMASK, "32'hffffffff"),
    ("a rw field acts write-only (reads 0)", REGS,
     "bus_rdata[15:8] = ctrl_prescale_o;", "bus_rdata[15:8] = 8'h0;"),
    ("unused bits read back PWDATA", REGS, "bus_rdata = 32'h0;", "bus_rdata = bus_wdata;"),
    ("read data is X for unused bits", REGS, "bus_rdata = 32'h0;", "bus_rdata = 32'hx;"),
    ("clear beats hardware set", REGS,
     "(status_done_o & ~clr_status[0]) | status_done_set_i;",
     "(status_done_o | status_done_set_i) & ~clr_status[0];"),
    ("only 4 address bits decoded", REGS, "(bus_addr == 8'h00);", "(bus_addr[3:0] == 4'h0);"),
    ("PREADY stuck low", BRIDGE, READY, "assign pready = 1'b0;"),
    ("PREADY adds a wait state", BRIDGE, READY,
     "reg waited = 1'b0;\n  always @(posedge clk) waited <= access && !waited;\n"
     "  assign pready = waited;"),
    ("PSLVERR never set", BRIDGE, "pslverr = bus_err;", "pslverr = 1'b0;"),
    ("PSLVERR high in SETUP", BRIDGE,
     "pslverr = bus_err;", "pslverr = bus_err || (psel && !penable);"),
    ("PSLVERR on a write to a read-only register", BRIDGE,
     "pslverr = bus_err;", "pslverr = bus_err || (access && pwrite && paddr == 8'h08);"),
    ("acts in SETUP, not ACCESS", BRIDGE,
     "access = psel && penable;", "access = psel && !penable;"),
    ("PSEL ignored", BRIDGE, "access = psel && penable;", "access = penable;"),
    ("reset made synchronous", REGS, "@(posedge clk or negedge rst_n)", "@(posedge clk)"),
]

# Broken masters from faults.py, for the three rules the block cannot break.
MASTER_BUGS = [
    ("master: PADDR moves in ACCESS", "AddressMovesDriver"),
    ("master: drops PSEL after SETUP", "DropsSelectDriver"),
    ("master: PSTRB high on reads", "StrobeOnReadDriver"),
]


def planted_timing_bugs():
    """The same list that tests regforge's own testbench, each as a whole broken file."""
    block = regmap.load(REGFORGE / "maps" / "timer.toml")
    text = regforge_cli.outputs(block, bus="apb")[REGS]
    return [(name, REGS, text, broken) for name, broken in timing_bugs(block, text, "apb")]


def main():
    clean = simulate("timer", "bug_none")
    if clean["checks"]:
        sys.exit(f"the unchanged block fails: {clean['checks']}")  # every bug would look caught

    runs = [(name, {"bug": (file, good, bad)}) for name, file, good, bad in BUGS + planted_timing_bugs()]
    runs += [(name, {"faulty_driver": driver}) for name, driver in MASTER_BUGS]
    results, fired = [], set()
    for i, (name, kwargs) in enumerate(runs):
        checks = simulate("timer", f"bug_{i:02}", **kwargs)["checks"]
        fired |= set(checks)
        first = min((c["transfer"] for c in checks.values()), default=None)
        results.append({"bug": name, "caught_by": list(checks), "first_transfer": first})
        by = ", ".join(checks) if checks else "nothing"
        when = f"from transfer {first}" if checks else ""
        print(f"{'caught' if checks else 'MISSED'}  {name:<43} {by}  {when}")

    missed = [r["bug"] for r in results if not r["caught_by"]]
    silent = [c for c in CHECKS if c not in fired]
    print(f"{len(results) - len(missed)} of {len(results)} planted bugs caught; "
          f"{len(fired)} of {len(CHECKS)} checks seen to fire")
    if silent:
        print(f"never fired: {', '.join(silent)}")
    rows = ",\n".join("  " + json.dumps(r) for r in results)
    (HERE / "results" / "bugs.json").write_text(f"[\n{rows}\n]\n")
    return 1 if missed or silent else 0


if __name__ == "__main__":
    sys.exit(main())
