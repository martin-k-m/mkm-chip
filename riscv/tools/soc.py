#!/usr/bin/env python3
"""The small computer of fpga/soc.v: simulate it, synthesize it, time it.

  soc.py sim             the Verilog source runs sw/soc/hello.c, serial line decoded
  soc.py faults          addresses where nothing is, and a trap without a handler
  soc.py bugs            planted bugs in fpga/soc.v that this simulation must catch
  soc.py gates           the same test on the netlist that yosys made for the iCE40
  soc.py timing [seeds]  place and route for the UP5K with nextpnr, several seeds:
                         the small computer, then the core alone (fpga/core_pins.v)

Nothing here touches a real FPGA. Clock speeds are estimates by nextpnr.
"""
import functools
import json
import re
import shutil
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import rv

OUT = rv.BUILD / "soc"
SOC = rv.ROOT / "fpga/soc.v"
SERIAL = [rv.ROOT.parent / "rtl/uart_tx.v", rv.ROOT.parent / "rtl/uart_rx.v"]
WORDS, MHZ = 1024, 12
NO_LATCH = "select -assert-none t:$sr t:$dlatch t:$adlatch t:$dlatchsr t:$_SR_* t:$_*LATCH*"

# name: values of these parameters. "kept" is the default in the Verilog.
PARAMETERS = ("PREDICT", "LOAD_USE", "ALIGN_ADDER", "FORWARD")
VARIANTS = {
    "before": (1, 1, 0, 1),          # the first version
    "kept": (1, 1, 1, 1),            # its critical path shortened
    "late load": (1, 2, 1, 1),       # one step further: loaded values go through the registers first
    "no predictor": (0, 1, 1, 1),    # what the branch predictor costs
    "no forwarding": (1, 1, 1, 0),   # what forwarding costs
}


def tag(name):
    return "".join(map(str, VARIANTS[name][:3])) + ("" if VARIANTS[name][3] else "-nofwd")


GREETING = "Hello from RV32I\nprimes: " + " ".join(
    str(n) for n in range(2, 60) if all(n % d for d in range(2, n))) + "\n> "
# What tb/tb_soc.v sends: "rv32z", a break, a broken byte with "{" right behind it, reset, then "abc" with nobody reading.
EXPECTED = GREETING + "RV32Z" + "?" + "?{" + GREETING + "!C"


def program(name):
    """Compile a program of sw/soc and write the RAM contents."""
    OUT.mkdir(parents=True, exist_ok=True)
    elf = rv.build_elf([rv.ROOT / "sw/crt0.S", rv.ROOT / f"sw/soc/{name}.c"], OUT / f"{name}.elf",
                       script=rv.ROOT / "sw/soc.ld", flags=["-O2", "-fno-tree-loop-distribute-patterns"])
    words = elf.with_suffix(".hex").read_text().split()
    assert len(words) <= WORDS
    elf.with_suffix(".hex").write_text("\n".join(words + ["00000000"] * (WORDS - len(words))) + "\n")


def hello():
    program("hello")


# program: (the bytes it must send, green LED, red LED)
FAULTS = {"early": ("x", 0, 1), "faults": ("55777511a", 0, 0)}


def faults():
    failed = False
    for name, (want, green, red) in FAULTS.items():
        program(name)
        out = OUT / f"sim-{name}"
        rv.run(["iverilog", "-g2012", "-Wno-timescale", "-s", "tb_faults", "-o", out,
                f'-Ptb_faults.PROGRAM="build/soc/{name}.hex"', rv.ROOT / "tb/tb_faults.v", SOC, *SERIAL, *rv.RTL])
        log = rv.run(["vvp", "-n", out], cwd=rv.ROOT)
        text = bytes(int(h, 16) if re.fullmatch("[0-9a-f]+", h) else 0
                     for h in re.findall(r"^RX (\S+)", log, re.M)).decode("latin-1")
        good = text == want and f"LEDS green={green} red={red}" in log
        failed |= not good
        print(f"sw/soc/{name}.c: {'as expected' if good else 'FAIL'}, sent {text!r}, "
              f"{re.search('LEDS.*', log)[0]}{'' if good else f'. Expected {want!r}, green={green} red={red}'}")
    return failed


def listen(sources, out, *flags):
    """Run tb/tb_soc.v. Returns None, or a text about what is wrong."""
    rv.run(["iverilog", "-g2012", "-Wno-timescale", *flags, "-s", "tb_soc", "-o", out,
            rv.ROOT / "tb/tb_soc.v", *sources])
    log = rv.run(["vvp", "-n", out], cwd=rv.ROOT)
    text = bytes(int(h, 16) if re.fullmatch("[0-9a-f]+", h) else 0
                 for h in re.findall(r"^RX (\S+)", log, re.M)).decode("latin-1")
    bad = re.findall(r"^(?:BAD|TIMEOUT).*", log, re.M)
    if text != EXPECTED:
        bad.append(f"received {text!r}")
    return "; ".join(bad) or None


def report(name, wrong):
    print(f"{name}: {'FAIL ' + wrong if wrong else f'{len(EXPECTED)} bytes received, all as expected'}")
    return bool(wrong)


def sim():
    failed = False
    for name, values in VARIANTS.items():
        wrong = listen([SOC, *SERIAL, *rv.RTL], OUT / f"sim-{tag(name)}",
                       *(f"-Ptb_soc.{p}={v}" for p, v in zip(PARAMETERS, values)))
        failed |= report(f"source, {name}", wrong)
    print(GREETING)
    return failed


BUGS = [
    ("a store does not wait for the sender", "!(at_data && is_store) || tx_ready", "1'b1"),
    ("a load from the serial port also sends", "dmem_req && at_data && is_store", "dmem_req && at_data"),
    ("a received byte is not forgotten", "if (io_read && at_data)  rx_full <= 1'b0;", ""),
    ("a lost byte is not reported", "rx_lost <= 1'b1;", ";"),
    ("a store to the serial port also goes to RAM", "dmem_req && is_ram && dmem_wstrb[b]",
     "dmem_req && dmem_wstrb[b]"),
    ("byte stores write the whole word", "dmem_wstrb[b])\n", "dmem_wstrb != 0)\n"),
    ("a load gets the instruction word", "from_ram ? ram_d", "from_ram ? ram_i"),
]


def bugs():
    missed = 0
    for i, (name, old, new) in enumerate(BUGS):
        text = SOC.read_text()
        assert text.count(old) == 1, f"{name}: the text to change must appear once"
        broken = OUT / f"bug{i}.v"
        broken.write_text(text.replace(old, new))
        wrong = listen([broken, *SERIAL, *rv.RTL], OUT / f"bug{i}")
        missed += not wrong
        print(f"{name:46}{'caught' if wrong else 'MISSED'}")
    print(f"planted bugs caught: {len(BUGS) - missed} of {len(BUGS)}")
    return bool(missed)


def tool(name):
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"{name} is not on the PATH: pip install -r fpga/requirements.txt")
    return Path(path)


def synth(name, top="soc", yosys=None):
    """Map one variant to iCE40 cells. Returns the cell counts. The top module is
    soc, core_pins (the core between registers) or rv32_core itself."""
    base = OUT / f"{top}-{tag(name)}"
    chparam = " ".join(f"-chparam {p} {v}" for p, v in zip(PARAMETERS, VARIANTS[name]))
    files = " ".join(str(f.relative_to(rv.ROOT.parent)) for f in [*rv.RTL, *SERIAL, SOC, rv.ROOT / "fpga/core_pins.v"])
    rel = base.relative_to(rv.ROOT.parent)
    yosys = yosys or tool("yowasp-yosys")
    # A yosys that the system installed (0.52 here) cannot take a text in
    # `hierarchy -chparam`; `chparam -set` before it does the same there.
    program, before, after = '"riscv/build/soc/hello.hex"', "", ""
    if top == "soc" and "yowasp" in Path(yosys).name:
        after = f"-chparam PROGRAM {program}"
    elif top == "soc":
        before = f"chparam -set PROGRAM {program} soc; "
    read = f"read_verilog -defer -sv {files}; {before}hierarchy -check -top {top} {chparam} {after}"
    # No latches and no loops, in a run of its own so the netlist below does not change.
    # synth_ice40 would turn a latch into LUTs. opt is where a "flip-flop" that never changes
    # on the clock shows as a latch.
    check = f"{read}; proc; {NO_LATCH}; flatten; check -assert; opt; {NO_LATCH}"
    rv.run([yosys, "-q", "-p", check], cwd=rv.ROOT.parent)
    rv.run([yosys, "-q", "-p",
            f"{read}; synth_ice40 -device u -top {top} -json {rel}.json; check -assert; "
            f"write_verilog -noattr {rel}.v; tee -q -o {rel}.stat stat -json"], cwd=rv.ROOT.parent)
    cells = json.loads(base.with_suffix(".stat").read_text())["design"]["num_cells_by_type"]
    return {"lut4": cells["SB_LUT4"], "flip_flops": sum(n for t, n in cells.items() if "DFF" in t),
            "block_ram": cells["SB_RAM40_4K"]}


def gates():
    synth("kept")
    share = tool("yowasp-yosys").parent.parent
    models = next(share.glob("lib/python3*/site-packages/yowasp_yosys/share/ice40/cells_sim.v"))
    return report("iCE40 netlist", listen([OUT / f"soc-{tag('kept')}.v", models], OUT / "sim-gates",
                                          "-DGATES", "-DNO_ICE40_DEFAULT_ASSIGNMENTS"))


@functools.lru_cache(maxsize=None)
def sources(name, top):
    """For a mapped netlist: a function from a net to the registers and memories that
    it depends on within the clock, through LUTs and carries only."""
    module = json.loads((OUT / f"{top}-{tag(name)}.json").read_text())["modules"][top]
    nets, driver, names = module["netnames"], {}, {}
    for cell in module["cells"].values():
        ways = cell["port_directions"]
        outputs = [b for p, bits in cell["connections"].items() if ways[p] == "output" for b in bits]
        if cell["type"] in ("SB_LUT4", "SB_CARRY"):
            inputs = [b for p, bits in cell["connections"].items() if ways[p] == "input" for b in bits]
            driver.update((b, inputs) for b in outputs)
    # The name of a register survives the mapping. Of several, take the shortest.
    for net, info in nets.items():
        if "_SB_" not in net and "$" not in net:
            for b in info["bits"]:
                if isinstance(b, int) and b not in driver and (b not in names or (net.count("."), len(net)) < (names[b].count("."), len(names[b]))):
                    names[b] = net
    known = {}

    def needs(bit):
        if bit not in known:
            known[bit] = frozenset().union(*map(needs, driver[bit])) if bit in driver else \
                frozenset({re.sub(r"\[\d+\]$|(\.\d+)+(_\w+)?$", "", names[bit])} if bit in names else ())
        return known[bit]

    def find(net):
        m = re.fullmatch(r"(.*)\[(\d+)\]", net)
        if net in nets:
            return needs(nets[net]["bits"][0])
        if m and m[1] in nets:
            return needs(nets[m[1]]["bits"][int(m[2]) - nets[m[1]].get("offset", 0)])
        return frozenset()                        # a net that nextpnr made
    return find


def joining(name, top, nets):
    """Which registers come in at each step of a path. This says what a path runs
    through: the names of the LUTs do not."""
    seen, steps = set(), []
    for net in nets:
        new = sources(name, top)(net) - seen
        seen |= new
        if new:
            steps.append(" ".join(sorted(new)))
    return " > ".join(steps)


@functools.lru_cache(maxsize=None)
def immediate_bits(name, top):
    """For the netlist of one variant: a function from a net name to the number of
    bits of ex_imm that the net depends on, through LUTs and carries only. The names
    in a mapped netlist say little; this shows what a path runs through. Steps with
    1, 2, 3, 4, 5 bits are the shifter: one more bit of the shift amount each time."""
    module = json.loads((OUT / f"{top}-{tag(name)}.json").read_text())["modules"][top]
    nets, driver = module["netnames"], {}
    for cell in module["cells"].values():
        if cell["type"] in ("SB_LUT4", "SB_CARRY"):
            ways = cell["port_directions"]
            inputs = [b for p, bits in cell["connections"].items() if ways[p] == "input" for b in bits]
            for p, bits in cell["connections"].items():
                if ways[p] == "output":
                    driver.update((b, inputs) for b in bits)
    imm, known = set(nets["core.ex_imm"]["bits"]), {}

    def needs(bit):
        if bit not in known:
            known[bit] = frozenset().union(*map(needs, driver[bit])) if bit in driver else frozenset({bit} & imm)
        return known[bit]

    def count(net):
        m = re.fullmatch(r"(.*)\[(\d+)\]", net)
        if net in nets:
            bit = nets[net]["bits"][0]
        elif m and m[1] in nets:
            bit = nets[m[1]]["bits"][int(m[2]) - nets[m[1]].get("offset", 0)]
        else:
            return None                           # a net that nextpnr made
        return len(needs(bit))
    return count


def place(name, seed, top="soc"):
    """Place and route once. Returns Fmax and the slowest path between two clock edges."""
    out = OUT / f"{'pnr' if top == 'soc' else 'pnr-core'}-{tag(name)}-{seed}"
    rv.run([tool("yowasp-nextpnr-ice40"), "-q", "--up5k", "--package", "sg48", "--freq", MHZ, "--timing-allow-fail",
            "--seed", seed, "--json", f"build/soc/{top}-{tag(name)}.json",
            *(["--pcf", "fpga/icebreaker.pcf"] if top == "soc" else []),
            "--asc", out.relative_to(rv.ROOT).with_suffix(".asc"),
            "--report", out.relative_to(rv.ROOT).with_suffix(".json"),
            "--log", out.relative_to(rv.ROOT).with_suffix(".log")], cwd=rv.ROOT)
    data = json.loads(out.with_suffix(".json").read_text())
    (clock, fmax), = data["fmax"].items()
    path = next(p["path"] for p in data["critical_paths"]
                if clock in p["from"] and clock in p["to"])
    parts = {k: sum(s["delay"] for s in path if (s["type"] == "routing") == (k == "wires"))
             for k in ("cells", "wires")}
    return {"seed": seed, "fmax": round(fmax["achieved"], 2),
            "from": f"{path[0]['from']['cell']}.{path[0]['from']['port']}",
            "to": f"{path[-1]['to']['cell']}.{path[-1]['to']['port']}",
            "imm_bits": [immediate_bits(name, top)(s["net"]) for s in path if s["type"] == "routing"],
            "joins": joining(name, top, [s["net"] for s in path if s["type"] == "routing"]),
            "luts": sum(s["type"] == "logic" for s in path),
            "cells_ns": round(parts["cells"], 1), "wires_ns": round(parts["wires"], 1),
            "logic_cells": data["utilization"]["ICESTORM_LC"]["used"]}


def timing(seeds):
    results = {}
    with ThreadPoolExecutor(rv.JOBS) as pool:
        sizes = dict(zip(VARIANTS, pool.map(synth, VARIANTS)))
        cores = dict(zip(VARIANTS, pool.map(lambda n: synth(n, "rv32_core"), VARIANTS)))
        list(pool.map(lambda n: synth(n, "core_pins"), VARIANTS))
        alone = {n: [pool.submit(place, n, s, "core_pins") for s in range(1, seeds + 1)] for n in VARIANTS}
        runs = {n: [pool.submit(place, n, s) for s in range(1, seeds + 1)] for n in VARIANTS}
        for name, jobs in runs.items():
            results[name] = dict(sizes[name], runs=[j.result() for j in jobs])
        for name, jobs in alone.items():
            results[name]["core"] = dict(cores[name], runs=[j.result() for j in jobs])
    (OUT / "timing.json").write_text(json.dumps(results, indent=1) + "\n")
    print(f"iCE40 UP5K sg48, nextpnr estimate over {seeds} seeds, clock needed: {MHZ} MHz")
    print(f"{'variant':14}{'LUT4':>6}{'cells':>7}{'FF':>5}{'BRAM':>6}{'median':>9}{'min':>7}{'max':>7}  MHz")
    for name, r in results.items():
        f = [x["fmax"] for x in r["runs"]]
        print(f"{name:14}{r['lut4']:>6}{r['runs'][0]['logic_cells']:>7}{r['flip_flops']:>5}{r['block_ram']:>6}"
              f"{statistics.median(f):>9.2f}{min(f):>7.2f}{max(f):>7.2f}")
    print(f"\nthe core alone, between registers. LUT4, FF and BRAM are the core without those registers")
    print(f"{'variant':14}{'LUT4':>6}{'FF':>5}{'BRAM':>6}{'median':>9}{'min':>7}{'max':>7}  MHz")
    kept = results["kept"]["core"]
    for name, r in results.items():
        c = r["core"]
        f = [x["fmax"] for x in c["runs"]]
        print(f"{name:14}{c['lut4']:>6}{c['flip_flops']:>5}{c['block_ram']:>6}"
              f"{statistics.median(f):>9.2f}{min(f):>7.2f}{max(f):>7.2f}"
              + (f"   costs {kept['lut4'] - c['lut4']} LUT4, {kept['flip_flops'] - c['flip_flops']} FF, "
                 f"{kept['block_ram'] - c['block_ram']} BRAM" if name.startswith("no ") else ""))
    for name, r in [*results.items(), *((f"{n}, core alone", r["core"]) for n, r in results.items())]:
        x = sorted(r["runs"], key=lambda x: x["fmax"])[len(r["runs"]) // 2]
        print(f"\ncritical path, {name}, seed {x['seed']}: {x['luts']} LUT or carry steps, "
              f"{x['cells_ns']} ns in cells, {x['wires_ns']} ns in wires\n  from {x['from'][:110]}\n  to   {x['to'][:110]}"
              f"\n  immediate bits each step depends on: {' '.join(map(str, x['imm_bits']))}"
              f"\n  registers that come in, step by step: {x['joins']}")
    recorded = json.loads((rv.ROOT / "fpga/timing.json").read_text())
    same = all(r["lut4"] == recorded.get(n, {}).get("lut4") and r["runs"] == recorded[n]["runs"][:seeds]
               and r["core"]["runs"] == recorded[n].get("core", {}).get("runs", [])[:seeds]
               for n, r in results.items())
    print(f"\nthe same as fpga/timing.json: {'yes' if same else 'NO'}")
    slow = [x["seed"] for x in results["kept"]["runs"] if x["fmax"] < MHZ]
    if slow:
        print(f"FAIL: seeds {slow} miss {MHZ} MHz")
    return bool(slow)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "sim"
    hello()
    if what == "timing":
        sys.exit(timing(int(sys.argv[2]) if len(sys.argv) > 2 else 10))
    sys.exit({"sim": sim, "faults": faults, "bugs": bugs, "gates": gates}[what]())
