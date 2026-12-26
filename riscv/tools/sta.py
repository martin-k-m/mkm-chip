#!/usr/bin/env python3
"""A static timing report for the core: the slowest path from one register to the next.

  sta.py [--seed 1]            synthesize, place and route the core, then report
  sta.py --report FILE         report a saved path again. Needs no yosys and no nextpnr
  ... --period 70 | --freq 14  the clock to check against. Without it: 12 MHz

Ends with an error if the path is too slow for the clock, or if the arcs do not add
up to nextpnr's own numbers. Every delay is an estimate by nextpnr. See TIMING.md.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import rv
import soc
from sta_sum import time_path

OUT = rv.BUILD / "sta"
TOP = "core_pins"                     # the core between registers, fpga/core_pins.v
KINDS = {"clk-to-q", "routing", "logic", "setup"}
NOT_COVERED = """What this is not (TIMING.md has the details):
  no hold check that says anything   nextpnr has no real hold data for the iCE40
  no I/O timing                      paths from and to pins have no limit here
  no clock skew, no uncertainty      this report has no term for them
  one corner                         one set of delays, no voltage or temperature
  an estimate                        no chip was measured"""


def version(name):
    p = subprocess.run([soc.tool(name), "--version"], capture_output=True, text=True, check=True)
    return re.search(r"Yosys [\d.]+|nextpnr-[\d.]*\d", p.stdout + p.stderr)[0]


def place_and_route(seed):
    """Run the tools once. Returns the slowest path in a small form that can be saved."""
    soc.OUT.mkdir(parents=True, exist_ok=True)
    soc.synth("kept", TOP)
    soc.place("kept", seed, TOP)
    base = soc.OUT / f"pnr-core-{soc.tag('kept')}-{seed}"
    report = json.loads(base.with_suffix(".json").read_text())
    (clock, fmax), = report["fmax"].items()
    path, = (p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == f"posedge {clock}")
    # The log says how much of this path is routing. Its last histogram starts at the
    # smallest slack, in ps: the same total as Fmax, seen from the 12 MHz clock.
    log = base.with_suffix(".log").read_text()
    wire = re.search(r"([\d.]+) ns logic, ([\d.]+) ns routing",
                     log.rpartition(f"Critical path report for clock '{clock}'")[2])[2]
    worst = re.search(r"^Info: \[ *(-?\d+),", log.rpartition("Slack histogram:")[2], re.M)[1]
    find, seen, arcs = soc.sources("kept", TOP), set(), []
    for s in path:
        (x0, y0), (x1, y1) = s["from"]["loc"], s["to"]["loc"]
        arc = {"kind": s["type"], "ns": round(s["delay"], 3)}
        if s["type"] == "routing":
            new = find(s["net"]) - seen
            seen |= new
            arc |= {"where": f"({x0},{y0}) to ({x1},{y1})", "joins": " ".join(sorted(new))}
        else:
            ports = dict.fromkeys((s["from"]["port"], s["to"]["port"]))
            arc |= {"where": f"({x1},{y1}) {' to '.join(ports)}"}
        arcs.append(arc)
    return {"seed": seed, "tools": [version("yowasp-yosys"), version("yowasp-nextpnr-ice40")],
            "start": path[1]["net"], "end": re.sub(r"_SB_.*", "", path[-1]["to"]["cell"]) + "." + path[-1]["to"]["port"],
            "nextpnr_fmax_mhz": fmax["achieved"], "nextpnr_target_mhz": fmax["constraint"],
            "nextpnr_worst_slack_ps": int(worst),
            "nextpnr_wire_ns": float(wire), "arcs": arcs}


def save(run, file):
    """JSON with one arc per line, so that a difference is easy to read."""
    head = json.dumps({k: v for k, v in run.items() if k != "arcs"}, indent=1)[:-2]
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(head + ',\n "arcs": [\n  ' + ",\n  ".join(map(json.dumps, run["arcs"])) + "\n ]\n}\n")


def disagreement(run):
    """Do the arcs give nextpnr's total (Fmax, smallest slack) and its share of wire? None, or a text."""
    arcs = [(a["kind"], a["ns"]) for a in run["arcs"]]
    kinds = [k for k, _ in arcs]
    if set(kinds) - KINDS or kinds[0] != "clk-to-q" or kinds[-1] != "setup" or kinds.count("setup") != 1:
        return f"this report does not know such a path: {' '.join(kinds)}"
    target = 1000 / run["nextpnr_target_mhz"]
    t = time_path(arcs, target)
    shortest, theirs = target - t.slack, 1000 / run["nextpnr_fmax_mhz"]
    if abs(shortest - theirs) > 0.002:
        return f"the arcs need a period of {shortest:.3f} ns, nextpnr's Fmax means {theirs:.3f} ns"
    if abs(t.slack - run["nextpnr_worst_slack_ps"] / 1000) > 0.002:
        return f"slack {t.slack:.3f} ns, nextpnr's smallest is {run['nextpnr_worst_slack_ps'] / 1000:.3f} ns"
    if abs(t.wire - run["nextpnr_wire_ns"]) > 0.006:
        return f"{t.wire:.3f} ns in wires, nextpnr says {run['nextpnr_wire_ns']:.2f} ns"
    return None


def text(run, period):
    """The report, and whether the path is fast enough."""
    arcs = run["arcs"]
    t = time_path([(a["kind"], a["ns"]) for a in arcs], period)
    shortest = period - t.slack
    lines = [f"Setup check, rv32_core between registers, iCE40 UP5K, seed {run['seed']}, {', '.join(run['tools'])}",
             f"Startpoint  {run['start']}", f"Endpoint    {run['end']}", "",
             f"{'arc':10}{'delay':>8}{'total':>9}  {'on the chip':20}registers that come in"]
    for a, total in zip(arcs, t.totals):
        lines.append(f"{a['kind']:10}{a['ns']:8.3f}{total:9.3f}  {a['where']:20}{a.get('joins', '')}".rstrip())
    met = t.slack >= 0
    lines += ["", f"{'clock period':24}{period:9.3f} ns   {1000 / period:.2f} MHz",
              f"{'setup':24}{arcs[-1]['ns']:9.3f} ns   {arcs[-1]['where']}",
              f"{'required, at the latest':24}{t.required:9.3f} ns   period - setup",
              f"{'arrival':24}{t.arrival:9.3f} ns",
              f"{'slack':24}{t.slack:9.3f} ns   {'MET' if met else 'VIOLATED'}", "",
              f"{'shortest period':24}{shortest:9.3f} ns   {1000 / shortest:.2f} MHz, the same as nextpnr's Fmax",
              f"{'in wires':24}{t.wire:9.3f} ns   {100 * t.wire / shortest:.0f} %",
              f"{'in cells, with setup':24}{shortest - t.wire:9.3f} ns   {100 - 100 * t.wire / shortest:.0f} %, "
              f"{sum(a['kind'] == 'logic' for a in arcs)} LUT or carry steps"]
    return "\n".join(lines), met


def positive(s):
    if not float(s) > 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return float(s)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--report", type=Path)
    clock = p.add_mutually_exclusive_group()
    clock.add_argument("--period", type=positive, help="ns")
    clock.add_argument("--freq", type=positive, help="MHz")
    a = p.parse_args()
    if a.report:
        run = json.loads(a.report.read_text())
    else:
        run = place_and_route(a.seed)
        save(run, OUT / f"seed{a.seed}.json")
    wrong = disagreement(run)
    if wrong:
        sys.exit(f"FAIL: {wrong}")
    report, met = text(run, a.period or 1000 / (a.freq or soc.MHZ))
    print(f"{report}\n\n{NOT_COVERED}")
    if not a.report:
        (OUT / f"seed{a.seed}.txt").write_text(report + "\n")
        print(f"\nwritten to build/sta/seed{a.seed}.txt and .json")
    return not met


if __name__ == "__main__":
    sys.exit(main())
