#!/usr/bin/env python3
"""`make demo`: the small computer of fpga/soc.v from program to numbers.

Needs iverilog. With yosys it also runs the synthesized iCE40 netlist and counts
cells. With nextpnr-ice40 it also estimates the clock speed. A step whose tool is
missing is skipped and says so. Nothing here touches an FPGA or a board.

  demo.py          the demo
  demo.py hex      write sw/soc/hello.hex again (needs `make setup`)
  demo.py check    fail if sw/soc/hello.hex is not what the source compiles to
"""
import json
import re
import shutil
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import rv
import soc

PREBUILT = rv.ROOT / "sw/soc/hello.hex"
HEX = soc.OUT / "hello.hex"
CLOCK_NS = 1000 / soc.MHZ
SEEDS = (1, 2, 3)
INSTALL = """Ubuntu:  sudo apt install make python3 iverilog yosys nextpnr-ice40
or, for the versions that CI and the README use, instead of the last two:
         pip install -r fpga/requirements.txt   (in a virtual environment)"""


def program():
    """Put the program where fpga/soc.v reads it. Returns how it was made."""
    if Path(f"{rv.GCC}gcc").exists():
        soc.hello()
        return "compiled now from sw/soc/hello.c"
    soc.OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy(PREBUILT, HEX)
    return "prebuilt sw/soc/hello.hex (no RISC-V compiler here; `make setup` fetches one)"


def simulate(sources, out, *flags):
    """Run tb/tb_demo.v. Returns the log and the bytes with their start times."""
    rv.run(["iverilog", "-g2012", "-Wno-timescale", *flags, "-s", "tb_demo", "-o", out,
            rv.ROOT / "tb/tb_demo.v", *sources])
    log = rv.run(["vvp", "-n", out], cwd=rv.ROOT)
    bad = re.findall(r"^(?:BAD|TIMEOUT).*", log, re.M)
    if bad or "\nDONE" not in log:
        raise SystemExit(f"FAIL: {bad or log}")
    received = [(int(h, 16), float(t)) for h, t in re.findall(r"^RX ([0-9a-f]+) (\d+)", log, re.M)]
    text = bytes(b for b, _ in received).decode("latin-1")
    if text != soc.GREETING + "A":
        raise SystemExit(f"FAIL: received {text!r}")
    return log, received


def version(path):
    """The first version number that the tool prints."""
    p = subprocess.run([path, "-V"], capture_output=True, text=True)
    found = re.search(r"(?:Yosys|Version|nextpnr-)\s*\(?(\d[\w.+-]*)", p.stdout + p.stderr)
    return found[1] if found else "?"


def cells_models(yosys):
    """The simulation models of the iCE40 cells that come with this yosys."""
    share = Path(yosys).resolve().parent.parent
    for pattern in ("lib/python3*/site-packages/yowasp_yosys/share/ice40/cells_sim.v",
                    "share/yosys/ice40/cells_sim.v"):
        for found in share.glob(pattern):
            return found
    return None


def place(nextpnr, seed):
    out = f"build/soc/demo-pnr-{seed}"
    rv.run([nextpnr, "-q", "--up5k", "--package", "sg48", "--freq", soc.MHZ, "--timing-allow-fail",
            "--seed", seed, "--json", f"build/soc/soc-{soc.tag('kept')}.json", "--pcf", "fpga/icebreaker.pcf",
            "--asc", f"{out}.asc", "--report", f"{out}.json", "--log", f"{out}.log"], cwd=rv.ROOT)
    (clock,) = json.loads((rv.ROOT / f"{out}.json").read_text())["fmax"].values()
    return clock["achieved"]


def row(name, value):
    print(f"  {name:28}{value}")


def demo():
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        raise SystemExit(f"make demo needs Icarus Verilog (iverilog).\n{INSTALL}")
    print(f"program: {program()}")

    print("\n[1/3] simulating the Verilog of the small computer")
    log, received = simulate([soc.SOC, *soc.SERIAL, *rv.RTL], soc.OUT / "demo-sim", "-DTRACE")
    print("serial output, then the echo of one byte, \"a\", sent to it:")
    print("".join(f"  | {line}\n" for line in bytes(b for b, _ in received).decode().split("\n")), end="")

    yosys = shutil.which("yowasp-yosys") or shutil.which("yosys")
    nextpnr = shutil.which("yowasp-nextpnr-ice40") or shutil.which("nextpnr-ice40")
    size = fmax = None
    print("\n[2/3] the synthesized iCE40 netlist, same test")
    if not yosys:
        print("  skipped: no yosys")
    else:
        size = soc.synth("kept", yosys=yosys)
        models = cells_models(yosys)
        if not models:
            print("  skipped: cells_sim.v of this yosys was not found")
        else:
            _, gates = simulate([soc.OUT / f"soc-{soc.tag('kept')}.v", models], soc.OUT / "demo-gates",
                                "-DGATES", "-DNO_ICE40_DEFAULT_ASSIGNMENTS")
            print(f"  yosys {version(yosys)}: the netlist sends the same {len(gates)} bytes")

    print("\n[3/3] place and route")
    if not size or not nextpnr:
        print(f"  skipped: no {'yosys' if not size else 'nextpnr-ice40'}")
    else:
        with ThreadPoolExecutor(rv.JOBS) as pool:
            fmax = list(pool.map(lambda s: place(nextpnr, s), SEEDS))
        print(f"  nextpnr {version(nextpnr)}, seeds {', '.join(map(str, SEEDS))}")

    c = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", re.search(r"^CORE (.*)", log, re.M)[1])}
    own = c["clocks"] - c["waits"]
    print("\nThe core, counted in simulation, from reset until the greeting is sent")
    row("clocks", f"{c['clocks']:,}")
    row("instructions", f"{c['instructions']:,}")
    row("CPI", f"{c['clocks'] / c['instructions']:.2f}, waits for the serial port included")
    row("CPI without those waits", f"{own / c['instructions']:.2f}")
    row("waiting for the serial port", f"{c['waits'] / c['clocks']:.1%} of all clocks")
    row("load-use stalls", f"{c['stalls'] / own:.1%} of the clocks without waits")
    row("flushes (2 clocks each)", f"{2 * c['flushes'] / own:.1%} of the clocks without waits")
    row("predictor hit rate", f"{c['right'] / c['jumps']:.1%} of {c['jumps']:,} branches and jumps")

    greeting = received[:len(soc.GREETING)]
    rate = (len(greeting) - 1) / ((greeting[-1][1] - greeting[0][1]) * 1e-9)
    sent = float(re.search(r"^SENT (\d+)", log, re.M)[1])
    echo = received[-1][1] - sent
    print(f"\nSerial line, computed from simulated clocks at {soc.MHZ} MHz. Not measured on a board")
    row("throughput", f"{rate:,.0f} bytes/s while printing (the line allows about 11,500)")
    row("echo latency", f"{echo / 1000:.1f} us, {echo / CLOCK_NS:,.0f} clocks: first bit in to first bit out, one byte")

    recorded = json.loads((rv.ROOT / "fpga/timing.json").read_text())["kept"]
    print("\niCE40 UP5K, the whole small computer. Tool estimates, no FPGA involved")
    if size:
        row("LUT4 / flip-flops / BRAM", f"{size['lut4']:,} of 5,280 / {size['flip_flops']:,} / {size['block_ram']} of 30")
    else:
        row("LUT4 / flip-flops / BRAM", f"not run here. Recorded in fpga/timing.json: {recorded['lut4']:,} / "
            f"{recorded['flip_flops']} / {recorded['block_ram']}")
    if fmax:
        row("Fmax", f"{statistics.median(fmax):.1f} MHz, median of {len(fmax)} seeds "
            f"({min(fmax):.1f} to {max(fmax):.1f}); the board clock is {soc.MHZ} MHz")
        if statistics.median(fmax) < soc.MHZ:
            row("", "BELOW the board clock with these tools (the README has the pinned ones)")
    else:
        middle = statistics.median(r["fmax"] for r in recorded["runs"])
        row("Fmax", f"not run here. Recorded in fpga/timing.json: {middle:.1f} MHz, median of {len(recorded['runs'])} seeds")
    print("\nThis has never run on an FPGA or a board.")
    if not (size and fmax):
        print(f"\nTo run the skipped steps:\n{INSTALL}")


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "demo"
    if what == "demo":
        return demo()
    soc.hello()
    if what == "hex":
        shutil.copy(HEX, PREBUILT)
    elif what != "check":
        raise SystemExit(__doc__)
    elif HEX.read_text() != PREBUILT.read_text():
        raise SystemExit("sw/soc/hello.hex is out of date: python3 tools/demo.py hex")
    else:
        print("sw/soc/hello.hex matches sw/soc/hello.c")


if __name__ == "__main__":
    main()
